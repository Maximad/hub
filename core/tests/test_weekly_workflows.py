from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.internet_billing import finalize_internet_session, meter_quote
from core.models import (
    ActivityLog, Category, GuestJourney, HubVisit, InternetSession,
    InventoryItem, Order, OrderItem, Payment, Product,
)
from core.services.guest_journey import prune, track_order
from core.services.weekly_review import build_week
from operations.services import current_business_date


@override_settings(PUBLIC_HOMEPAGE_ENABLED=True, PUBLIC_JOURNEY_METRICS=False)
class WeeklyWorkflows(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username='owner-week', phone='8851', role='admin')
        self.product = Product.objects.create(
            name_ar='شاي', price_syp=100, category=Category.objects.create(name_ar='مشروبات'),
        )
        self.now = timezone.now()

    def sale(self, **kwargs):
        order = Order.objects.create(**kwargs)
        item = OrderItem.objects.create(
            order=order, product=self.product, product_name_ar_snapshot=self.product.name_ar,
            quantity=1, unit_price_syp_snapshot=100, line_total_syp_snapshot=100,
        )
        return order, item

    def test_owner_view_and_scope(self):
        url = reverse('staff_weekly_review')
        self.assertNotEqual(self.client.get(url).status_code, 200)
        waiter = get_user_model().objects.create_user(username='weekwaiter', phone='8843', role='waiter')
        self.client.force_login(waiter)
        self.assertNotEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.owner)
        inventory = InventoryItem.objects.create(name_ar='قهوة', low_stock_threshold=5)
        visit = HubVisit.objects.create()
        order, item = self.sale(visit=visit)
        self.sale()
        Payment.objects.create(order=order, amount_syp=30, method='cash')
        OrderItem.objects.filter(pk=item.pk).update(estimated_line_cost_syp_snapshot=20)
        response = self.client.get(url)
        self.assertContains(response, 'مراجعة الأسبوع')
        self.assertEqual(response.context['coverage'], 50)
        self.assertEqual(response.context['settlement']['visits']['total'], 70)
        self.assertEqual(response.context['settlement']['orders']['total'], 100)
        self.assertEqual(response.context['products'][0]['missing'], 1)
        self.assertGreaterEqual(response.context['unverified'], 1)
        ActivityLog.objects.create(action='inventory_stock_count_confirmed', details={'item_id': inventory.pk})
        counted = build_week(current_business_date())
        self.assertEqual(counted['unverified'], response.context['unverified'] - 1)
        self.assertEqual(counted['low'], response.context['low'] + 1)

    def test_service_stages_and_open_meter(self):
        order, item = self.sale()
        for age, status in [(17, 'accepted'), (10, 'ready'), (5, 'served')]:
            log = ActivityLog.objects.create(action='order_item_prep_status_changed',
                details={'item_id': item.pk, 'new_status': status})
            ActivityLog.objects.filter(pk=log.pk).update(created_at=self.now - timedelta(minutes=age))
        rows = build_week(current_business_date())['service']
        self.assertEqual({row['phase']: row['median'] for row in rows}, {'ready': 7, 'served': 5})
        visit = HubVisit.objects.create()
        meter = InternetSession.objects.create(
            visit=visit, start_time=self.now - timedelta(minutes=17), rate_per_hour_syp=600,
            network_provider=InternetSession.NetworkProvider.MANUAL, status=InternetSession.Status.ACTIVE,
        )
        quote = meter_quote(meter, at=self.now)
        self.assertEqual(quote['calculated_total_syp'], 300)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse('staff_cashier_order', args=[visit.public_code])), 'تكلفة مؤقتة')
        self.assertContains(self.client.get(reverse('staff_cashier_order', args=[visit.public_code]),
                                           {'panel': 'payment'}), 'تكلفة مؤقتة')
        meter.refresh_from_db()
        self.assertEqual(meter.status, InternetSession.Status.ACTIVE)
        self.assertEqual(build_week(current_business_date())['settlement']['meters'], 1)
        meter.network_provider = InternetSession.NetworkProvider.MIKROTIK
        self.assertTrue(meter_quote(meter)['pending'])
        meter.refresh_from_db()
        final = finalize_internet_session(meter, self.owner, ended_at=self.now)
        self.assertEqual(final.payable_total_syp, quote['calculated_total_syp'])
        self.assertIsNone(meter_quote(final))

    @override_settings(PUBLIC_VENUE_CONTACT='javascript:alert(1)')
    def test_empty_calendar_and_safe_links(self):
        page = self.client.get('/')
        self.assertContains(page, '12 منتصف الليل')
        self.assertContains(page, 'الدوام والموقع')
        self.assertContains(page, '36.569678')
        self.assertNotContains(page, 'غير معتمدين للنشر')
        self.assertNotContains(page, 'شوف شو في بالهَبّ')
        self.assertNotContains(page, 'javascript:alert')
        self.assertNotContains(page, 'data-observe=')
        self.assertFalse(GuestJourney.objects.exists())

    @override_settings(PUBLIC_JOURNEY_METRICS=True)
    def test_opt_in_and_deduplication(self):
        url = reverse('guest_journey')
        self.assertNotContains(self.client.get('/', HTTP_DNT='1'), 'data-observe=')
        for step in ('intent', 'home', 'intent'):
            token = self.client.get('/').context['journey']
            self.client.post(url, {'journey': token, 'step': step})
        self.assertTrue(GuestJourney.objects.get().visit_intent)
        token = self.client.get(reverse('menu_public')).context['journey']
        self.client.post(url, {'journey': token + 'x', 'step': 'cart'})
        self.assertEqual(GuestJourney.objects.count(), 1)
        for _ in range(2):
            response = self.client.post(url, {'journey': token, 'step': 'cart'})
        order, _ = self.sale(status=Order.Status.ACCEPTED)
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(2):
                track_order(response.wsgi_request, order, None)
        self.assertEqual(GuestJourney.objects.count(), 2)
        row = build_week(current_business_date())['journeys'].get(channel='menu')
        self.assertEqual((row['starts'], row['submitted'], row['accepted']), (1, 1, 1))
        GuestJourney.objects.filter(channel='menu').update(business_date=current_business_date()-timedelta(days=35))
        self.assertEqual(prune(), 1)
        self.assertTrue(Order.objects.filter(pk=order.pk).exists())
