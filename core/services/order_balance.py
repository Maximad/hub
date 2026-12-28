"""Database equivalent of total minus active payments for queue selection."""
from django.db.models import BigIntegerField, Exists, F, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Cast, Coalesce, Greatest

from core.models import InternetSession, Order, OrderDiscount, OrderItem, Payment


def order_balance():
    """Order.total_syp - paid_syp, aggregated independently to avoid join fan-out."""
    def amount(qs, field):
        grouped = (qs.filter(order_id=OuterRef('pk')).order_by()
                   .values('order_id').annotate(value=Sum(field)).values('value'))
        return Coalesce(Subquery(grouped, output_field=BigIntegerField()), 0, output_field=BigIntegerField())

    items = amount(OrderItem.objects, Coalesce(
        'line_total_syp_snapshot', Cast('quantity', BigIntegerField()) * F('unit_price_syp_snapshot'),
        output_field=BigIntegerField(),
    ))
    discount = amount(OrderDiscount.objects.filter(is_active=True), 'amount_syp')
    payments = amount(Payment.objects.filter(is_active=True, is_reversed=False)
                      .exclude(method=Payment.Method.UNPAID), 'amount_syp')
    subtotal = Greatest(items, 0, output_field=BigIntegerField())
    total = Greatest(subtotal + F('delivery_fee_syp') - discount, 0, output_field=BigIntegerField())
    return total - payments


def cashier_queue(visits, orders):
    # Apply eligibility in SQL before paging. The final bill is recalculated by
    # visit_financials / Order, never posted from these list annotations.
    balances = (Order.objects.filter(visit_id=OuterRef('pk')).exclude(status=Order.Status.CANCELLED)
                .order_by().values('visit_id').annotate(balance=Sum(order_balance())).values('balance'))
    active = InternetSession.objects.filter(
        visit_id=OuterRef('pk'), status=InternetSession.Status.ACTIVE,
        entitlement_id__isnull=True, billing_mode=InternetSession.BillingMode.OPEN_METERED,
    )
    visits = visits.alias(
        due=Coalesce(Subquery(balances, output_field=BigIntegerField()), 0, output_field=BigIntegerField()),
        metered=Exists(active),
    ).order_by('-last_activity_at', '-pk')
    orders = orders.alias(due=order_balance())
    return (visits.filter(Q(due__gt=0) | Q(metered=True)), orders.filter(due__gt=0),
            visits.filter(due__lte=0, metered=False), orders.filter(due__lte=0))
