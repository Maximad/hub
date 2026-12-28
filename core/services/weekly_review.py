"""Bounded owner review. Never infer a cost, a visit or a renewal from missing data."""
from collections import defaultdict
from datetime import timedelta
from math import ceil
from statistics import median

from django.conf import settings
from django.db.models import Count, Exists, F, Min, OuterRef, Q, Sum
from django.utils import timezone

from catalog.models import PrepStation
from core.models import (
    ActivityLog, DailyClose, GuestJourney, HubVisit, InternetSession, InventoryItem,
    Order, StockMovement,
)
from core.services.margins import item_estimated_cost_syp
from core.services.operational_completeness import counted_inventory_ids, verified_low_stock_items
from core.services.order_balance import cashier_queue
from core.services.sales_reporting import day_range_utc, report_orders
from core.services.visits import customer_visit_queryset
from events.models import Event
from members.models import MembershipSubscription
from reservations.models import EventAdmission, EventAttendanceRequest


def _timing(values):
    if not values:
        return None
    values.sort()
    return {'n': len(values), 'median': round(median(values), 1),
            'p90': round(values[ceil(len(values) * .9) - 1], 1)}


def _service(start, end):
    pending = defaultdict(dict)
    samples = defaultdict(list)
    product_times = defaultdict(list)
    logs = ActivityLog.objects.filter(
        action='order_item_prep_status_changed', created_at__gte=start, created_at__lt=end,
    ).order_by('created_at', 'pk').values_list('created_at', 'details')
    for at, details in logs.iterator():
        item = details.get('item_id')
        if not item:
            continue
        state = pending[item]
        status = details.get('new_status')
        if status == 'accepted':
            state.clear()
            state['accepted'] = at
        if status == 'ready':
            state['ready'] = at
        if status not in ('ready', 'served'):
            continue
        previous = state.pop('accepted' if status == 'ready' else 'ready', None)
        if previous is None:
            continue
        elapsed = (at - previous).total_seconds() / 60
        hour = timezone.localtime(previous).hour
        group = (details.get('station_id'), hour - hour % 4, status)
        samples[group].append(elapsed)
        if status == 'ready':
            product_times[item].append(elapsed)
    stations = PrepStation.objects.in_bulk({key[0] for key in samples if key[0]})
    rows = []
    for (station, hour, status), minutes in samples.items():
        name = stations[station].name_ar if station in stations else 'غير محددة'
        rows.append({'station': name, 'hour': f'{hour:02d}:00', 'phase': status, **_timing(minutes)})
    return sorted(rows, key=lambda row: (row['station'], row['hour'], row['phase'])), product_times


def _menu(start, end, product_times):
    rows = {}
    gross = covered = 0
    orders = report_orders(start, end).exclude(status=Order.Status.CANCELLED).exclude(
        notes__startswith='[PRE_SYSTEM_HISTORICAL_SALES]')
    for order in orders.iterator(chunk_size=300):
        for item in order.items.all():
            product = item.product
            row = rows.setdefault(product.pk, {
                'id': product.pk, 'name': product.name_ar, 'available': product.is_available,
                'units': 0, 'sales': 0, 'missing': 0, 'cost': 0, 'times': [],
            })
            sale = item.line_total_syp_snapshot
            if sale is None:
                sale = item.unit_price_syp_snapshot * item.quantity
            row['sales'] += sale
            row['units'] += item.quantity
            row['times'].extend(product_times.get(item.pk, ()))
            gross += sale
            cost, _ = item_estimated_cost_syp(item, allow_current_product_cost=False)
            if cost is None:
                row['missing'] += item.quantity
            else:
                row['cost'] += cost
                covered += sale
    best = sorted(rows.values(), key=lambda row: (-row['sales'], row['id']))[:10]
    for row in best:
        row['time'] = _timing(row.pop('times'))
    return best, round(100 * covered / gross, 1) if gross > 0 else None


def _settlement():
    visits, orders, _, _ = cashier_queue(
        customer_visit_queryset(HubVisit.objects.filter(status=HubVisit.Status.OPEN)),
        Order.objects.filter(visit__isnull=True).exclude(status=Order.Status.CANCELLED),
    )
    def age(qs, field):
        return qs.filter(due__gt=0).annotate(amount=F('due')).aggregate(
            count=Count('pk'), total=Sum('amount'), oldest=Min(field),
        )
    return {'visits': age(visits, 'opened_at'), 'orders': age(orders, 'created_at'),
            'meters': visits.filter(metered=True).count()}


def _journeys(first, last):
    rows = GuestJourney.objects.filter(business_date__range=(first, last)).values('channel', 'takeaway')
    return rows.annotate(
        starts=Count('pk'), intent=Count('pk', filter=Q(visit_intent=True)),
        submitted=Count('order'), accepted=Count('order', filter=Q(order__status__in=[
            Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY, Order.Status.SERVED,
        ])),
    ).order_by('channel', 'takeaway')


def build_week(last):
    first = last - timedelta(days=6)
    start, _ = day_range_utc(first)
    _, end = day_range_utc(last)
    end = min(end, timezone.now())
    service, product_times = _service(start, end)
    products, coverage = _menu(start, end, product_times)
    materials = set(InventoryItem.objects.filter(is_active=True).values_list('pk', flat=True))
    waste = StockMovement.objects.filter(
        movement_type=StockMovement.MovementType.WASTE, business_date__range=(first, last),
    )
    expiries = MembershipSubscription.objects.filter(
        ends_at__gte=start, ends_at__lt=end, activated_at__isnull=False,
    ).exclude(status=MembershipSubscription.Status.CANCELLED)
    continuation = MembershipSubscription.objects.filter(
        member_id=OuterRef('member_id'), plan_id=OuterRef('plan_id'), starts_at=OuterRef('ends_at'),
        activated_at__isnull=False, payment__is_active=True, payment__is_reversed=False,
    ).exclude(status=MembershipSubscription.Status.CANCELLED).exclude(pk=OuterRef('pk'))
    requests = EventAttendanceRequest.objects.filter(created_at__gte=start, created_at__lt=end)
    sessions = InternetSession.objects.filter(
        billing_mode=InternetSession.BillingMode.OPEN_METERED,
        ended_at__gte=start, ended_at__lt=end,
    ).exclude(status__in=[InternetSession.Status.CANCELLED, InternetSession.Status.ACTIVE])
    minutes = charges = 0
    for session in sessions.iterator():
        minutes += session.actual_duration_minutes or 0
        charges += session.payable_total_syp or 0
    return {
        'first': first, 'last': last, 'service': service, 'products': products, 'coverage': coverage,
        'unverified': len(materials - counted_inventory_ids(materials)),
        'low': len(verified_low_stock_items()), 'settlement': _settlement(),
        'waste': waste.aggregate(total=Sum('total_value_syp'), missing=Count('pk', filter=Q(total_value_syp=None))),
        'variances': DailyClose.objects.filter(business_date__range=(first, last), status=DailyClose.Status.CLOSED)
            .exclude(cash_difference_syp=0).order_by('business_date'),
        'expiries': expiries.count(), 'renewed': expiries.filter(Exists(continuation)).count(),
        'minutes': minutes, 'charges': charges, 'requests': requests.count(),
        'approved': requests.filter(status=EventAttendanceRequest.Status.APPROVED).count(),
        'admissions': EventAdmission.objects.filter(first_recorded_at__gte=start, first_recorded_at__lt=end)
            .aggregate(n=Sum('arrived_count'))['n'] or 0,
        'events': Event.objects.filter(starts_at__gte=start, starts_at__lt=end).order_by('starts_at'),
        'enabled': settings.PUBLIC_JOURNEY_METRICS, 'journeys': _journeys(first, last),
    }
