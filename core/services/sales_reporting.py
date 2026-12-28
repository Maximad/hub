"""Shared order-period facts. Cash close uses the posted ledger separately."""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone

from django.conf import settings
from django.db.models import Prefetch, Sum
from django.utils.timezone import get_current_timezone

from core.models import Expense, InternetSession, Order, OrderConsumption, OrderDiscount, OrderItem, Payment, Purchase, PurchasePayment
from core.services.margins import item_margin
from operations.dates import current_business_date


def day_range_utc(day):
    start = datetime.combine(day, time(settings.BUSINESS_DAY_CUTOFF_HOUR), tzinfo=get_current_timezone())
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def report_orders(start, end):
    return (
        Order.objects.filter(created_at__gte=start, created_at__lt=end)
        .select_related('table', 'table__room')
        .prefetch_related(
            Prefetch('items', queryset=OrderItem.objects.select_related('product')),
            'payments', 'discounts', 'consumptions__discount',
        ).order_by('-created_at', '-pk')
    )


def empty_day():
    return {
        'units_sold': 0, 'fallback_cost_lines': 0,
        'orders_count': 0, 'gross_sales': 0, 'net_sales': 0, 'order_total': 0, 'subtotal_total': 0, 'delivery_fee_total': 0, 'paid_total': 0, 'remaining_total': 0,
        'cash_total': 0, 'manual_transfer_total': 0, 'free_total': 0, 'discount_total': 0, 'discounts_syp': 0,
        'cancelled_count': 0, 'cancelled_value': 0, 'served_or_paid_count': 0, 'unpaid_orders_count': 0, 'partial_orders_count': 0, 'partial_payments_syp': 0, 'non_cash_sales_syp': 0,
        'delivery_order_count': 0, 'delivery_gross_sales': 0, 'delivery_fees_total': 0, 'unpaid_delivery_orders': 0, 'cancelled_delivery_orders': 0, 'takeaway_order_count': 0,
        'estimated_cost_syp': 0, 'estimated_gross_margin_syp': 0, 'margin_known_sales_syp': 0, 'products_missing_cost_count': 0, 'comp_value_syp': 0, 'owner_personal_value_syp': 0,
        'hub_hospitality_units': 0, 'owner_personal_units': 0,
        'internet_workspace_sessions_count': 0, 'internet_workspace_raw_minutes': 0, 'internet_workspace_billable_minutes': 0, 'internet_workspace_revenue_syp': 0,
        'internet_workspace_prepaid_minutes_used': 0, 'internet_workspace_metered_revenue_syp': 0, 'internet_workspace_cancelled_sessions': 0, 'internet_workspace_unpaid_orders': 0,
    }


def add_order(sums, order):
    """Retain cancelled orders for audit, without adding any sale, debt or cost."""
    total = order.total_syp
    methods = {}
    if order.status == Order.Status.CANCELLED:
        sums['cancelled_count'] += 1
        sums['cancelled_value'] += total
        if order.is_delivery:
            sums['cancelled_delivery_orders'] += 1
        return methods
    paid = order.paid_syp
    remaining = max(total - paid, 0)
    for payment in order.payments.all():
        if payment.counts_toward_balance:
            methods[payment.method] = methods.get(payment.method, 0) + payment.amount_syp
    if order.is_delivery:
        sums['delivery_order_count'] += 1
        sums['delivery_gross_sales'] += total
        sums['delivery_fees_total'] += max(order.delivery_fee_syp or 0, 0)
        if remaining > 0:
            sums['unpaid_delivery_orders'] += 1
        if order.delivery_status == Order.DeliveryStatus.CANCELLED:
            sums['cancelled_delivery_orders'] += 1
    if order.fulfillment_mode == Order.FulfillmentMode.TAKEAWAY:
        sums['takeaway_order_count'] += 1
    if order.status == Order.Status.SERVED or remaining == 0:
        sums['served_or_paid_count'] += 1
    if remaining > 0:
        sums['unpaid_orders_count'] += 1
    if paid > 0 and remaining > 0:
        sums['partial_orders_count'] += 1
        sums['partial_payments_syp'] += remaining
    sums['orders_count'] += 1
    sums['gross_sales'] += order.subtotal_syp + order.service_fee_syp + max(order.delivery_fee_syp or 0, 0)
    sums['discounts_syp'] += order.discount_syp
    active_consumptions = [
        entry for entry in order.consumptions.all() if entry.discount.is_active
    ]
    owner_entries = [
        entry for entry in active_consumptions
        if entry.category == OrderConsumption.Category.OWNER_PERSONAL
    ]
    sums['owner_personal_units'] += sum(entry.quantity for entry in owner_entries)
    sums['hub_hospitality_units'] += sum(
        entry.quantity for entry in active_consumptions
        if entry.category == OrderConsumption.Category.HUB_HOSPITALITY
    )
    owner_discount_ids = {entry.discount_id for entry in owner_entries}
    sums['owner_personal_value_syp'] += sum(entry.retail_value_syp for entry in owner_entries)
    sums['comp_value_syp'] += sum(
        d.amount_syp for d in order.discounts.all()
        if d.is_active and d.discount_type == OrderDiscount.DiscountType.COMP
        and d.pk not in owner_discount_ids
    )
    for item in order.items.all():
        sums['units_sold'] += item.quantity
        im = item_margin(item, allow_current_product_cost=True)
        if im['used_current_cost']:
            sums['fallback_cost_lines'] += 1
        if im['estimated_cost_syp'] is None:
            sums['products_missing_cost_count'] += 1
        else:
            sums['estimated_cost_syp'] += im['estimated_cost_syp']
            sums['estimated_gross_margin_syp'] += im['estimated_margin_syp']
            sums['margin_known_sales_syp'] += im['revenue_syp']
    sums['net_sales'] += total
    sums['order_total'] += total
    sums['subtotal_total'] += order.subtotal_syp
    sums['delivery_fee_total'] += max(order.delivery_fee_syp or 0, 0)
    sums['paid_total'] += paid
    sums['remaining_total'] += remaining
    sums['cash_total'] += methods.get(Payment.Method.CASH, 0)
    sums['manual_transfer_total'] += methods.get(Payment.Method.MANUAL_TRANSFER, 0)
    sums['free_total'] += methods.get(Payment.Method.FREE, 0)
    sums['discount_total'] += methods.get(Payment.Method.MEMBER_DISCOUNT, 0)
    sums['non_cash_sales_syp'] += methods.get(Payment.Method.MANUAL_TRANSFER, 0) + methods.get(Payment.Method.FREE, 0) + methods.get(Payment.Method.MEMBER_DISCOUNT, 0)
    return methods


def add_session(sums, sess):
    sums['internet_workspace_sessions_count'] += 1
    sums['internet_workspace_raw_minutes'] += sess.effective_duration_minutes or 0
    sums['internet_workspace_billable_minutes'] += sess.billable_minutes or 0
    if sess.status == InternetSession.Status.CANCELLED:
        sums['internet_workspace_cancelled_sessions'] += 1
        return
    sums['internet_workspace_revenue_syp'] += sess.payable_total_syp or 0
    sums['internet_workspace_prepaid_minutes_used'] += sess.member_minutes_used or 0
    if sess.billing_mode == InternetSession.BillingMode.OPEN_METERED:
        sums['internet_workspace_metered_revenue_syp'] += sess.payable_total_syp or 0
    if sess.linked_order_id and sess.status in {InternetSession.Status.UNPAID, InternetSession.Status.BILLED}:
        sums['internet_workspace_unpaid_orders'] += 1


def period_days(first, last):
    """Read each source for the whole interval. Bound prefetch memory on busy days."""
    start, _ = day_range_utc(first)
    _, end = day_range_utc(last)
    days = defaultdict(empty_day)
    for order in report_orders(start, end).iterator(chunk_size=500):
        add_order(days[current_business_date(order.created_at)], order)
    for session in InternetSession.objects.filter(started_at__gte=start, started_at__lt=end).iterator():
        add_session(days[current_business_date(session.started_at)], session)

    def amounts(qs, date_field, value_field, key):
        rows = (qs.filter(**{date_field + '__range': (first, last)})
                .order_by().values(date_field).annotate(amount=Sum(value_field)))
        for row in rows:
            days[row[date_field]][key] = row['amount']

    amounts(Expense.objects.exclude(status=Expense.Status.CANCELLED),
            'business_date', 'amount_syp', 'expenses_total_syp')
    amounts(Purchase.objects.exclude(status=Purchase.Status.CANCELLED),
            'business_date', 'total_syp', 'purchases')
    # This is the paid portion of purchases in the period, not cash flow by posting date.
    amounts(PurchasePayment.objects.filter(reversed_at__isnull=True)
            .exclude(purchase__status=Purchase.Status.CANCELLED),
            'purchase__business_date', 'amount_syp', 'purchases_paid')
    return days
