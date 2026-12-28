import csv
from io import StringIO
from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Category, CancellationReason, Order, OrderItem, Payment, Product
from core.views_legacy import _build_day_report


@override_settings(ALLOWED_HOSTS=['testserver'], SECURE_SSL_REDIRECT=False,
                   BUSINESS_DAY_CUTOFF_HOUR=4, TIME_ZONE='Asia/Damascus')
class SalesConsistencyTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='reporter', phone='919', role='admin')
        self.client.force_login(self.user)
        self.product = Product.objects.create(name_ar='شاي', price_syp=100,
            category=Category.objects.create(name_ar='مشروبات'), estimated_unit_cost_syp=40)
        self.day = date(2026, 11, 30)

    def order(self, at=None):
        order = Order.objects.create()
        OrderItem.objects.create(order=order, product=self.product, product_name_ar_snapshot='شاي',
                                 quantity=1, unit_price_syp_snapshot=100, line_total_syp_snapshot=100)
        at = at or datetime(2026, 11, 30, 12)
        Order.objects.filter(pk=order.pk).update(created_at=at.replace(tzinfo=ZoneInfo('Asia/Damascus')))
        return order

    def summary(self, first=None, last=None):
        return self.client.get(reverse('staff_reports_home'), {
            'date_from': first or self.day, 'date_to': last or self.day,
        }).context

    def test_cancelled_only_and_mixed(self):
        cancelled = self.order()
        Order.transition_status(cancelled.pk, actor=self.user, new_status=Order.Status.CANCELLED,
                                cancellation_reason=CancellationReason.STAFF_MISTAKE)
        totals = self.summary()['totals']
        for field in ('net_sales_syp', 'gross_sales_syp', 'units_sold', 'estimated_cost_syp', 'estimated_margin_syp'):
            self.assertEqual(totals[field], 0)
        self.assertIsNone(totals['recorded_operating_result_syp'])
        self.assertEqual(totals['cancelled_value'], 100)
        self.order()
        self.assertEqual(self.summary()['totals']['recorded_operating_result_syp'], 60)
        rows, sums = _build_day_report(self.day)
        self.assertEqual(sums['unpaid_orders_count'], 1)
        self.assertEqual(sums['orders_count'], 1)
        self.assertEqual(sum(r['total'] for r in rows), 100)

    def test_reversed_tender_does_not_inflate_cash(self):
        order = self.order()
        Payment.objects.create(order=order, method='cash', amount_syp=100, is_active=False,
                               is_reversed=True, reversal_reason=CancellationReason.STAFF_MISTAKE,
                               reversed_at=timezone.now())
        Payment.objects.create(order=order, method='manual_transfer', amount_syp=100)
        totals = self.summary()['totals']
        self.assertEqual(totals['cash_on_orders_syp'], 0)
        self.assertEqual(totals['transfer_on_orders_syp'], 100)
        self.assertEqual(totals['payments_on_orders_syp'], 100)
        csv = self.client.get(reverse('staff_reports_day_csv'), {'date': self.day})
        self.assertContains(csv, 'manual_transfer:100')
        self.assertNotContains(csv, 'cash:100')

    def test_export_has_consistent_columns_and_bounded_session_queries(self):
        order = self.order()
        Order.objects.filter(pk=order.pk).update(delivery_address='ساحة, "هَبّ"')
        Order.transition_status(order.pk, actor=self.user, new_status=Order.Status.CANCELLED,
                                cancellation_reason=CancellationReason.STAFF_MISTAKE)
        url = reverse('staff_reports_day_csv')
        with CaptureQueriesContext(connection) as first:
            self.client.get(url, {'date': self.day})
        for _ in range(10):
            self.order()
        with CaptureQueriesContext(connection) as second:
            response = self.client.get(url, {'date': self.day})
        self.assertLessEqual(len(second), len(first) + 2)
        rows = list(csv.DictReader(StringIO(response.content.decode())))
        self.assertEqual(len(rows), 11)
        self.assertTrue(all(None not in row.values() and None not in row for row in rows))
        cancelled = next(row for row in rows if row['cancelled_value_syp'] == '100')
        self.assertEqual(cancelled['delivery_address'], 'ساحة, "هَبّ"')
        self.assertEqual(cancelled['total'], '0')

    def test_current_product_cost_does_not_certify_an_old_margin(self):
        order = self.order()
        order.items.update(estimated_line_cost_syp_snapshot=None, estimated_unit_cost_syp_snapshot=None)
        result = self.summary()['totals']
        self.assertEqual(result['fallback_cost_lines'], 1)
        self.assertIsNone(result['recorded_operating_result_syp'])

    def test_overnight_and_comparable_days(self):
        self.order(datetime(2026, 12, 1, 3, 59))
        self.order(datetime(2026, 12, 1, 4))
        self.assertEqual(_build_day_report(self.day)[1]['gross_sales'], 100)
        self.assertEqual(self.summary()['totals']['net_sales_syp'], 100)
        self.order(datetime(2026, 11, 1, 9))
        summary = self.summary(date(2026, 11, 1), date(2026, 12, 1))
        self.assertEqual(summary['monthly_rows'][1]['revenue_change_percent'], 0)
        self.assertEqual(summary['monthly_rows'][1]['comparison_days'], 1)
        self.assertEqual(summary['totals']['net_sales_syp'], 300)

    @patch('core.views.staff_reports.current_business_date', return_value=date(2026, 12, 28))
    def test_empty_range_query_budget_and_month_boundaries(self, _):
        self.summary()
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse('staff_reports_home'))
        self.assertEqual(response.context['date_from'], date(2026, 9, 1))
        self.assertEqual(len(response.context['monthly_rows']), 4)
        self.assertLess(len(queries), 100)
