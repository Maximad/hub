"""Day-close, daily reporting, and management performance views."""
from calendar import monthrange
from datetime import timedelta
from types import SimpleNamespace

from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.conf import settings

from accounts.permissions import is_owner_or_admin, require_staff_capability
from core.services.sales_reporting import period_days
from operations.services import current_business_date
from core.models import Order, OrderItem
from core.views_legacy import (

    _day_range_utc,
    _parse_range_dates,
    _product_margin_context,
    staff_reports_home as staff_reports_legacy_home,
    staff_reports_day,
    staff_reports_day_csv,
    staff_product_margin_report,
    staff_product_margin_csv,
    staff_close_day_print,
)
from operations.views import staff_business_day as staff_close_day


HISTORICAL_ORDER_PREFIX = '[PRE_SYSTEM_HISTORICAL_SALES]'


def _performance_dates(request):
    """Default to the current month plus the preceding three calendar months."""
    if request.GET.get('date_from') or request.GET.get('date_to'):
        return _parse_range_dates(request)
    today = current_business_date()
    first_of_month = today.replace(day=1)
    date_from = first_of_month
    for _ in range(3):
        date_from = (date_from - timedelta(days=1)).replace(day=1)
    return date_from, today


def _pct_change(current, previous):
    if previous in (None, 0):
        return None
    return round(((current - previous) / previous) * 100, 1)


def _new_metrics():
    return {
        'fallback_cost_lines': 0,
        'cancelled_count': 0,
        'cancelled_value': 0,
        'units_sold': 0,
        'hub_hospitality_units': 0,
        'owner_personal_units': 0,
        'orders_count': 0,
        'product_sales_syp': 0,
        'gross_sales_syp': 0,
        'discounts_syp': 0,
        'net_sales_syp': 0,
        'estimated_cost_syp': 0,
        'estimated_margin_syp': 0,
        'margin_known_sales_syp': 0,
        'expenses_syp': 0,
        'purchases_syp': 0,
        'purchases_paid_syp': 0,
        'payments_on_orders_syp': 0,
        'cash_on_orders_syp': 0,
        'transfer_on_orders_syp': 0,
        'comp_value_syp': 0,
        'internet_workspace_revenue_syp': 0,
    }


def _decorate_metrics(metrics, *, historical=False):
    product_sales = metrics['product_sales_syp']
    known_sales = metrics['margin_known_sales_syp']
    margin = metrics['estimated_margin_syp']
    metrics['cost_coverage_percent'] = (
        round((known_sales / product_sales) * 100, 1) if product_sales else None
    )
    metrics['estimated_margin_percent'] = (
        round((margin / known_sales) * 100, 1) if known_sales else None
    )
    complete_cost = product_sales > 0 and known_sales >= product_sales
    # Purchases are intentionally not subtracted here: they create inventory and
    # would double-count cost of goods already represented by estimated COGS.
    metrics['recorded_operating_result_syp'] = (
        metrics['net_sales_syp'] - metrics['estimated_cost_syp'] - metrics['expenses_syp']
        if complete_cost and not historical and not metrics['fallback_cost_lines']
        else None
    )
    metrics['historical_import'] = historical
    return metrics


@require_staff_capability('reports')
def staff_performance_report(request):
    """Range-based management view built from Hub's existing report calculations."""
    date_from, date_to = _performance_dates(request)
    start_utc, _ = _day_range_utc(date_from)
    _, end_utc = _day_range_utc(date_to)

    historical_orders = Order.objects.filter(
        created_at__gte=start_utc,
        created_at__lt=end_utc,
        notes__startswith=HISTORICAL_ORDER_PREFIX,
    ).exclude(status=Order.Status.CANCELLED)
    historical_months = {
        current_business_date(order.created_at).strftime('%Y-%m')
        for order in historical_orders.only('created_at')
    }
    historical_needs_review = OrderItem.objects.filter(
        order__in=historical_orders,
        item_note__contains='review=needs_review',
    ).count()

    totals = _new_metrics()
    days = period_days(date_from, date_to)
    monthly = {}
    month = date_from.replace(day=1)
    while month <= date_to:
        monthly[month] = _new_metrics()
        if (month.year, month.month) == (date_to.year, date_to.month):
            break
        month += timedelta(days=monthrange(month.year, month.month)[1])

    for current, sums in days.items():
        day_values = {
            'units_sold': sums['units_sold'],
            'fallback_cost_lines': sums['fallback_cost_lines'],
            'cancelled_count': sums['cancelled_count'],
            'cancelled_value': sums['cancelled_value'],
            'hub_hospitality_units': int(sums.get('hub_hospitality_units') or 0),
            'owner_personal_units': int(sums.get('owner_personal_units') or 0),
            'orders_count': int(sums.get('orders_count') or 0),
            'product_sales_syp': int(sums.get('subtotal_total') or 0),
            'gross_sales_syp': int(sums.get('gross_sales') or 0),
            'discounts_syp': int(sums.get('discounts_syp') or 0),
            'net_sales_syp': int(sums.get('net_sales') or 0),
            'estimated_cost_syp': int(sums.get('estimated_cost_syp') or 0),
            'estimated_margin_syp': int(sums.get('estimated_gross_margin_syp') or 0),
            'margin_known_sales_syp': int(sums.get('margin_known_sales_syp') or 0),
            'expenses_syp': int(sums.get('expenses_total_syp') or 0),
            'purchases_syp': int(sums.get('purchases') or 0),
            'purchases_paid_syp': int(sums.get('purchases_paid') or 0),
            'payments_on_orders_syp': int(sums.get('paid_total') or 0),
            'cash_on_orders_syp': int(sums.get('cash_total') or 0),
            'transfer_on_orders_syp': int(sums.get('manual_transfer_total') or 0),
            'comp_value_syp': int(sums.get('comp_value_syp') or 0),
            'internet_workspace_revenue_syp': int(sums.get('internet_workspace_revenue_syp') or 0),
        }
        bucket = monthly[current.replace(day=1)]
        for key, value in day_values.items():
            totals[key] += value
            bucket[key] += value

    monthly_rows = []
    previous = None
    for month, row in monthly.items():
        month_key = month.strftime('%Y-%m')
        _decorate_metrics(row, historical=month_key in historical_months)
        row.update(month=month_key, revenue_change_percent=None, units_change_percent=None)
        if previous is not None and previous >= date_from:
            # Compare the same number of days, even across a short February.
            count = min(monthrange(previous.year, previous.month)[1],
                        monthrange(month.year, month.month)[1], (date_to - month).days + 1)
            row['comparison_days'] = count
            for key, field in [('gross_sales', 'revenue_change_percent'), ('units_sold', 'units_change_percent')]:
                def subtotal(start):
                    return sum(days.get(start + timedelta(days=n), {}).get(key, 0) for n in range(count))
                row[field] = _pct_change(subtotal(month), subtotal(previous))
        monthly_rows.append(row)
        previous = month

    has_historical = bool(historical_months)
    _decorate_metrics(totals, historical=has_historical)

    # Reuse the existing product-margin engine, but do not hide inactive legacy
    # products: historical sales can legitimately reference them.
    product_params = request.GET.copy()
    product_params['date_from'] = date_from.isoformat()
    product_params['date_to'] = date_to.isoformat()
    product_params['only_active'] = '0'
    product_params['only_sold'] = '1'
    product_context = _product_margin_context(SimpleNamespace(GET=product_params))
    sold_rows = [row for row in product_context['rows'] if row['units_sold'] > 0]
    missing_cost_rows = [row for row in sold_rows if row['missing_cost']]

    quality_notes = []
    if totals['fallback_cost_lines']:
        quality_notes.append(
            f"استُخدمت الكلفة الحالية في {totals['fallback_cost_lines']} سطر بيع دون كلفة محفوظة. "
            "تغطية الكلفة تشمل التقديرات الحالية، ونتيجة التشغيل غير متاحة لهذه الفترة."
        )
    if has_historical:
        quality_notes.append(
            'تتضمن الفترة مبيعات تاريخية مجمعة قبل تشغيل النظام. عدد الطلبات ومتوسط الطلب والتحصيل لا يمثلان الواقع التاريخي.'
        )
        if totals['payments_on_orders_syp'] == 0:
            quality_notes.append(
                'لم تُنشأ دفعات وهمية للمبيعات التاريخية؛ الصفر في التحصيل التاريخي لا يعني وجود ذمم على الزبائن.'
            )
        if totals['expenses_syp'] == 0:
            quality_notes.append('لا توجد مصروفات تاريخية مسجلة ضمن هذه الفترة حتى الآن.')
        if totals['purchases_syp'] == 0:
            quality_notes.append('لا توجد مشتريات تاريخية مسجلة ضمن هذه الفترة حتى الآن.')
    if historical_needs_review:
        quality_notes.append(
            f'هناك {historical_needs_review} صفاً تاريخياً معلماً للمراجعة التفصيلية دون أن يمنع احتسابه في المبيعات.'
        )
    if missing_cost_rows:
        quality_notes.append(
            f'هناك {len(missing_cost_rows)} منتجاً مبيعاً بلا كلفة مقدرة؛ الهامش والنتيجة التشغيلية غير مكتملين.'
        )

    today = current_business_date()
    current_month_start = today.replace(day=1)
    previous_end = current_month_start - timedelta(days=1)
    presets = [
        {'label': label, 'date_from': first.isoformat(), 'date_to': last.isoformat()}
        for label, first, last in (
            ('اليوم', today, today), ('آخر 7 أيام', today - timedelta(days=6), today),
            ('الشهر الحالي', current_month_start, today),
            ('الشهر السابق', previous_end.replace(day=1), previous_end),
            ('آخر 90 يوماً', today - timedelta(days=89), today),
        )
    ]

    context = {
        'date_from': date_from,
        'date_to': date_to,
        'totals': totals,
        'monthly_rows': monthly_rows,
        'can_view_week': is_owner_or_admin(request.user),
        'top_products': product_context['cards']['best_revenue'][:5],
        'top_categories': product_context['section_rows'][:5],
        'missing_cost_rows': missing_cost_rows,
        'historical_months': sorted(historical_months),
        'historical_needs_review': historical_needs_review,
        'quality_notes': quality_notes,
        'presets': presets,
        'cutoff': f'{settings.BUSINESS_DAY_CUTOFF_HOUR:02d}:00',
    }
    return render(request, 'staff/reports_performance.html', context)


# Make the reports landing page the management dashboard. Detailed day/product
# reports keep their existing URLs and are linked from the dashboard.
staff_reports_home = staff_performance_report


@require_staff_capability('reports')
def weekly_review(request):
    if not is_owner_or_admin(request.user):
        raise PermissionDenied
    from core.services.weekly_review import build_week
    end = current_business_date()
    return render(request, 'staff/weekly_review.html', build_week(end))
