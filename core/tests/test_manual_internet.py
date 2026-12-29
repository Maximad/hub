from datetime import timedelta
import uuid

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import (
    ActivityLog, Category, FinancialAccount, HubVisit, HubVisitBrowserCredential,
    InternetNetworkOperation, InternetPackage, InternetSession, Member, Order, OrderItem,
    Payment, Product, SystemSetting,
)
from core.services.internet_access import create_entitlement
from core.services.manual_internet import finish_manual_session, passes
from core.services.visits import issue_visit_credential
from core.settings_helpers import get_system_settings
from internet.models import InternetSessionNetworkOperation
from members.models import MembershipPlan, MembershipSubscription


@override_settings(ALLOWED_HOSTS=['testserver'], SECURE_SSL_REDIRECT=False, STORAGES={
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class ManualInternetTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(username='desk', role='admin', phone='0999111010')
        self.cashier = get_user_model().objects.create_user(username='till', role='cashier', phone='0999111011')
        self.client.force_login(self.admin)
        self.product = Product.objects.create(category=Category.objects.create(name_ar='خدمات'),
                                               name_ar='وقت', price_syp=6000, product_type='internet')
        self.policy = SystemSetting.objects.create(
            manual_internet_enabled=True, customer_visits_enabled=True,
            customer_internet_self_service_enabled=True, fast_internet_staff_approval_required=False,
            default_rate_per_hour_syp=6000, default_minimum_minutes=0, internet_service_product=self.product,
        )
        self.desk = reverse('staff_internet')
        get_system_settings.cache_clear()
        self.addCleanup(get_system_settings.cache_clear)

    def tearDown(self):
        self.assertFalse(InternetNetworkOperation.objects.exists())
        self.assertFalse(InternetSessionNetworkOperation.objects.exists())

    def payload(self, **fields):
        return dict({'guest_name': 'رامي', 'mode': 'meter', 'key': str(uuid.uuid4()),
                     'confirmed': 'on', 'rate': 6000}, **fields)

    def start(self, **fields):
        data = self.payload(**fields)
        response = self.client.post(self.desk, data)
        self.assertEqual(response.status_code, 302, response.context['form'].errors if response.context else '')
        return InternetSession.objects.get(manual_start_key=data['key'])

    def age(self, session, minutes):
        start = timezone.now() - timedelta(minutes=minutes)
        InternetSession.objects.filter(pk=session.pk).update(started_at=start, start_time=start)
        session.refresh_from_db()

    def end(self, session, **fields):
        response = self.client.post(reverse('staff_internet_end', args=[session.pk]), fields)
        session.refresh_from_db()
        return response

    def test_staff_confirmed_start_and_replay_freeze_terms_and_post_once(self):
        self.client.force_login(self.cashier)
        self.assertContains(self.client.get(self.desk), 'data-manual-panel')
        self.assertEqual(self.client.post(self.desk, self.payload(confirmed='')).status_code, 200)
        self.assertEqual(self.client.post(self.desk, self.payload(rate=1)).status_code, 200)
        self.assertFalse(HubVisit.objects.exists())
        self.policy.default_daily_cap_syp = 2200
        self.policy.save()
        data = self.payload(guest_phone='0999999921')
        s = self.start(**data)
        self.client.post(self.desk, data)
        self.client.post(self.desk, self.payload(visit=s.visit_id))
        self.client.post(self.desk, self.payload(guest_phone=data['guest_phone']))
        self.assertEqual(InternetSession.objects.count(), 1)
        self.assertEqual(HubVisit.objects.count(), 1)
        self.assertFalse(Order.objects.exists())
        self.age(s, 22)
        panel = self.client.get(self.desk, {'panel': 'active'})
        self.assertEqual(panel.context['rows'][0]['quote']['calculated_total_syp'], 2200)
        self.policy.default_rate_per_hour_syp = 9000
        self.policy.internet_service_product = None
        self.policy.save()
        self.assertEqual(self.client.get(reverse('staff_internet_end', args=[s.pk])).status_code, 200)
        self.assertEqual(self.end(s).status_code, 302)
        self.end(s)
        self.assertEqual(s.visit.remaining_syp, 2200)
        self.assertEqual(OrderItem.objects.get().product, self.product)
        self.assertEqual(Order.objects.get().pk, s.linked_order_id)
        self.assertFalse(Payment.objects.exists())
        self.assertEqual(self.client.get(self.desk).context['review'].count(), 1)
        self.client.post(reverse('manual_internet_review', args=[s.pk]))
        self.assertFalse(self.client.get(self.desk).context['review'].exists())
        self.assertEqual(s.visit.remaining_syp, 2200)

    @override_settings(COLLECTION_ACCOUNT_CODES={'cash': 'cash:test', 'revenue': 'revenue:test'})
    def test_cashier_settles_food_and_running_meter_together_once(self):
        for code, kind, scope in [('cash:test', 'asset', 'cashbox'), ('revenue:test', 'revenue', 'operating')]:
            FinancialAccount.objects.create(code=code, name_ar=code, account_type=kind, scope=scope,
                                            is_active=True, negative_balance_policy='allow')
        visit = HubVisit.objects.create(guest_name='رامي')
        order = Order.objects.create(visit=visit)
        water = Product.objects.create(category=self.product.category, name_ar='ماء', price_syp=500)
        OrderItem.objects.create(order=order, product=water, quantity=1, product_name_ar_snapshot='ماء',
                                 unit_price_syp_snapshot=500, line_total_syp_snapshot=500)
        s = self.start(visit=visit.pk)
        self.age(s, 16)
        url = reverse('staff_cashier_pay', args=[visit.public_code])
        data = {'action': 'settle_close', 'method': 'cash', 'idempotency_key': 'manual-visit-settlement'}
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse('staff_cashier_order', args=[visit.public_code])).status_code, 200)
        self.client.post(url, data)
        self.client.post(url, data)
        s.refresh_from_db()
        visit.refresh_from_db()
        self.assertEqual(s.status, 'billed')
        self.assertEqual(visit.status, 'closed')
        self.assertEqual(visit.paid_syp, 3500)
        self.assertEqual(visit.remaining_syp, 0)
        self.assertEqual(visit.orders.count(), 2)
        self.assertEqual(self.client.get(self.desk).context['review'].get().pk, s.pk)

    def test_package_sale_not_charged_twice_or_beyond_reservation(self):
        package = InternetPackage.objects.create(name_ar='رصيد', price_syp=5500, access_mode='allowance',
                                                  total_minutes_limit=60, activation_policy='on_first_use')
        data = self.payload(mode='package', package=package.pk, guest_phone='0999999921')
        s = self.start(**data)
        self.client.post(self.desk, data)
        self.assertEqual(s.visit.remaining_syp, 5500)
        self.assertEqual(s.authorized_minutes, 60)
        InternetSession.objects.filter(pk=s.pk).update(authorized_until=timezone.now()+timedelta(minutes=4))
        self.assertEqual(self.client.get(self.desk).context['soon_count'], 1)
        InternetSession.objects.filter(pk=s.pk).update(authorized_until=timezone.now()-timedelta(minutes=2))
        self.assertEqual(self.client.get(self.desk).context['due_count'], 1)
        self.age(s, 62)
        self.end(s)
        self.end(s)
        self.assertEqual(s.entitlement.minutes_used, 60)
        self.assertEqual(s.visit.remaining_syp, 5500)
        self.assertEqual(Order.objects.count(), 1)
        self.assertFalse(Payment.objects.exists())
        self.assertFalse(passes().filter(pk=s.entitlement_id).exists())

    def test_membership_consumes_only_owner_minutes_without_sale(self):
        member = Member.objects.create(name_ar='عضو', phone='0999909999')
        plan = MembershipPlan.objects.create(code='credit', name_ar='عضوية')
        sub = MembershipSubscription.objects.create(
            member=member, plan=plan, starts_at=timezone.now()-timedelta(days=1), status='active',
            remaining_internet_minutes=90,
            benefit_snapshot=[{'rule_id': 1, 'benefit_type': 'internet_minutes', 'value_integer': 90}])
        pkg = InternetPackage.objects.create(name_ar='دقائق', price_syp=0, access_mode='membership_credit',
                                              member_only=True, guest_allowed=False)
        grant = create_entitlement(pkg, member=member, subscription=sub)
        self.assertEqual(self.client.post(self.desk, self.payload(mode='pass', voucher=grant.access_code)).status_code, 200)
        self.assertFalse(InternetSession.objects.exists())
        s = self.start(mode='pass', voucher=grant.access_code, member=member.pk)
        self.age(s, 9.5)
        self.end(s)
        self.end(s)
        sub.refresh_from_db()
        self.assertEqual(sub.remaining_internet_minutes, 80)
        self.assertFalse(Order.objects.exists())

    def test_included_minutes_without_preissued_voucher_are_reused_and_capped(self):
        member = Member.objects.create(name_ar='فادي', phone='0999999951')
        sub = MembershipSubscription.objects.create(
            member=member, plan=MembershipPlan.objects.create(code='minutes', name_ar='عضوية'),
            starts_at=timezone.now()-timedelta(days=1), status='active', remaining_internet_minutes=12,
            benefit_snapshot=[{'rule_id': 2, 'benefit_type': 'internet_minutes', 'value_integer': 12}])
        first = self.start(mode='membership', member=member.pk)
        self.assertEqual(first.authorized_minutes, 12)
        self.age(first, 4.5)
        self.end(first)
        second = self.start(mode='membership', member=member.pk)
        self.assertEqual(second.entitlement_id, first.entitlement_id)
        self.assertEqual(second.authorized_minutes, 7)
        self.age(second, 12)
        self.end(second)
        sub.refresh_from_db()
        self.assertEqual(sub.remaining_internet_minutes, 0)
        self.client.post(self.desk, self.payload(mode='membership', member=member.pk))
        self.assertEqual(InternetSession.objects.count(), 2)
        self.assertFalse(Order.objects.exists())

    def test_closed_guest_allowance_requires_original_phone_and_preserves_receipt(self):
        pkg = InternetPackage.objects.create(name_ar='رصيد', price_syp=1200, access_mode='allowance',
                                              total_minutes_limit=30)
        phone = '0999999951'
        s = self.start(mode='package', package=pkg.pk, guest_phone=phone)
        self.age(s, 6.5)
        self.end(s)
        Payment.objects.create(order=s.entitlement.order, method='cash', amount_syp=1200, created_by=self.admin)
        self.client.post(reverse('staff_visit_detail', args=[s.visit.public_code]), {'action': 'close'})
        s.visit.refresh_from_db()
        self.assertEqual(s.visit.status, 'closed')
        fields = dict(mode='pass', voucher=s.entitlement.access_code)
        self.client.post(self.desk, self.payload(**fields, guest_phone='0999999952'))
        self.assertEqual(InternetSession.objects.count(), 1)
        second = self.start(**fields, guest_phone=phone)
        self.assertEqual(second.authorized_minutes, 23)
        self.assertIsNone(second.visit_id)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(s.visit.paid_syp, 1200)

    def test_expiring_subscription_limits_minutes_and_raises_alert(self):
        member = Member.objects.create(name_ar='منى', phone='0999999951')
        sub = MembershipSubscription.objects.create(
            member=member, plan=MembershipPlan.objects.create(code='ending', name_ar='عضوية'),
            starts_at=timezone.now()-timedelta(days=1), ends_at=timezone.now()+timedelta(minutes=4, seconds=30),
            status='active', remaining_internet_minutes=90,
            benefit_snapshot=[{'rule_id': 2, 'benefit_type': 'internet_minutes', 'value_integer': 90}])
        s = self.start(mode='membership', member=member.pk)
        self.assertEqual(s.reserved_minutes, 4)
        self.assertEqual(self.client.get(self.desk).context['soon_count'], 1)
        self.age(s, 12)
        self.end(s)
        sub.refresh_from_db()
        self.assertEqual(sub.remaining_internet_minutes, 86)

    def test_staff_only_mode_guest_privacy_and_manager_waiver(self):
        self.policy.customer_internet_self_service_enabled = False
        self.policy.save()
        guest = Client()
        self.assertNotContains(guest.get(reverse('wifi_entry')), 'request_fast_approval')
        guest.post(reverse('wifi_entry'), dict(wifi_action='request_fast_approval',
                                                guest_name='منى', guest_phone='0999999951'))
        self.assertFalse(HubVisit.objects.exists())
        self.client.force_login(self.cashier)
        self.client.post(self.desk, self.payload(mode='free'))
        self.assertFalse(InternetSession.objects.exists())
        s = self.start()
        _, guest.cookies['hub_visit'] = issue_visit_credential(s.visit)
        self.assertEqual(guest.post(reverse('visit_internet_session_stop', args=[s.public_code])).status_code, 404)
        self.age(s, 20)
        self.assertEqual(self.end(s, total='0', reason='عطل').status_code, 403)
        self.client.force_login(self.admin)
        self.end(s, total='0', reason='عطل')
        self.assertEqual(s.calculated_total_syp, 3000)
        self.assertEqual(s.payable_total_syp, 0)
        self.assertFalse(Order.objects.exists())
        self.assertNotContains(self.client.get(reverse('staff_internet_session', args=[s.pk])), 'تفاصيل سجل الشبكة')
        self.end(self.start(mode='free'))
        self.assertFalse(Order.objects.exists())

    def test_failed_or_rejected_requests_do_not_leave_bills(self):
        guest = Client()
        self.assertContains(guest.get(reverse('menu_public')), reverse('wifi_entry'))
        guest.post(reverse('wifi_entry'), dict(wifi_action='request_fast_approval', guest_name='ريم',
                                                guest_phone='0999999951'))
        credential = HubVisitBrowserCredential.objects.get()
        self.client.post(reverse('staff_fast_internet_approval', args=[credential.pk]), {'decision': 'rejected'})
        self.client.post(self.desk, self.payload(visit=credential.visit_id, credential_id=credential.pk))
        pkg = InternetPackage.objects.create(name_ar='أعضاء', price_syp=1000, session_minutes_limit=60,
                                              guest_allowed=False, member_only=True)
        self.client.post(self.desk, self.payload(mode='package', package=pkg.pk))
        self.assertEqual(HubVisit.objects.count(), 1)
        self.assertFalse(InternetSession.objects.exists())
        self.assertFalse(Order.objects.exists())
        self.assertFalse(Payment.objects.exists())

    def test_guest_request_never_starts_automatically_and_only_bound_browser_can_stop(self):
        guest = Client()
        url = reverse('wifi_entry')
        self.assertContains(guest.get(url), 'request_fast_approval')
        guest.post(url, {'wifi_action': 'start_guest_wifi'})
        guest.post(reverse('visit_internet_start'), {})
        self.assertFalse(InternetSession.objects.exists())
        request = {'wifi_action': 'request_fast_approval', 'guest_name': 'ليلى',
                   'guest_phone': '0999999921', 'next': 'current_visit'}
        guest.post(url, request)
        credential = HubVisitBrowserCredential.objects.get()
        self.assertEqual(credential.fast_internet_approval, 'pending')
        self.assertFalse(InternetSession.objects.exists())
        self.assertEqual(self.client.get(self.desk, {'request': credential.pk}).status_code, 200)
        s = self.start(visit=credential.visit_id, credential_id=credential.pk, guest_name='')
        self.assertContains(guest.get(reverse('current_visit')), 'إيقاف الفوترة')
        other = Client()
        _, other.cookies['hub_visit'] = issue_visit_credential(s.visit)
        stop = reverse('visit_internet_session_stop', args=[s.public_code])
        self.assertEqual(other.post(stop).status_code, 404)
        self.assertEqual(guest.post(stop).status_code, 302)
        s.refresh_from_db()
        self.assertEqual(s.status, 'billed')
        guest.post(url, request)
        credential.refresh_from_db()
        self.assertEqual(credential.fast_internet_approval, 'pending')

    def test_correct_disconnect_time_once_with_reason_only_by_manager(self):
        s = self.start()
        self.age(s, 70)
        end = s.effective_started_at + timedelta(minutes=14)
        correction = timezone.localtime(end).strftime('%Y-%m-%dT%H:%M')
        self.client.force_login(self.cashier)
        self.assertEqual(self.end(s, at=correction, reason='انقطاع').status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.end(s, at=correction).status_code, 200)
        self.assertEqual(self.end(s, at='2099-01-01T10:00', reason='انقطاع').status_code, 200)
        self.assertEqual(s.status, 'active')
        self.end(s, at=correction, reason='انقطاع')
        finish_manual_session(s, actor=self.admin, at=s.ended_at, reason='انقطاع')
        self.assertEqual(s.payable_total_syp, 1500)
        self.assertEqual(ActivityLog.objects.get(action='internet.manual_ended').details['reason'], 'انقطاع')

    def test_switch_preserves_private_access_but_blocks_customer_sessions(self):
        from core.models import InternetEntitlement
        from core.services.internet_internal_access import INTERNAL_ORIGINS

        self.policy.manual_internet_enabled = False
        self.policy.save()
        for origin in INTERNAL_ORIGINS:
            grant = InternetEntitlement.objects.create(origin_type=origin, access_mode='unlimited',
                                                       status='active', activation_policy='manual')
            InternetSession.objects.create(entitlement=grant, billing_mode='prepaid', start_time=timezone.now())
        url = reverse('manual_internet_settings')
        data = dict(manual_internet_enabled='on', allow_guest_internet_sessions='on',
                    default_rate_per_hour_syp=6000, default_minimum_minutes=0,
                    default_rounding_increment_minutes=15, default_minimum_charge_syp=0, default_free_grace_minutes=0)
        walk_in = InternetSession.objects.create(start_time=timezone.now(), billing_mode='open_metered')
        self.assertContains(self.client.post(url, data), 'أنه جلسات الإنترنت السابقة')
        walk_in.status = 'ended'
        walk_in.save()
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertFalse(self.client.get(self.desk).context['rows'])
        self.assertEqual(InternetSession.objects.filter(status='active').count(), len(INTERNAL_ORIGINS))
        self.assertFalse(Order.objects.exists())

    def test_configuration_opt_in_and_package_editor(self):
        self.policy.manual_internet_enabled = False
        self.policy.internet_service_product = None
        self.policy.save()
        url = reverse('manual_internet_settings')
        self.client.force_login(self.cashier)
        self.assertIn(self.client.get(url).status_code, (302, 403))
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 200)
        policy = dict(manual_internet_enabled='on', allow_guest_internet_sessions='on',
                      internet_metered_enabled='on', default_rate_per_hour_syp=6000, default_minimum_minutes=0,
                      default_rounding_increment_minutes=15, default_minimum_charge_syp=0, default_free_grace_minutes=0)
        self.assertEqual(self.client.post(url, policy).status_code, 302)
        self.policy.refresh_from_db()
        self.assertTrue(self.policy.manual_internet_enabled)
        self.assertFalse(self.policy.internet_service_product.visible_on_pos)
        add = reverse('manual_package_add')
        data = dict(name_ar='نصف ساعة', price_syp=2500, access_mode='timed_session', is_active='on',
                    guest_allowed='on', validity_unit='')
        self.assertEqual(self.client.post(add, data).status_code, 200)
        response = self.client.post(add, dict(data, session_minutes_limit=30))
        self.assertEqual(response.status_code, 302, response.context['form'].errors if response.context else '')
        s = self.start(mode='package', package=InternetPackage.objects.get().pk)
        self.assertEqual(s.authorized_minutes, 30)
        self.client.post(url, dict(policy, manual_internet_enabled=''))
        self.policy.refresh_from_db()
        self.assertTrue(self.policy.manual_internet_enabled)
        self.end(s)
        self.assertFalse(passes().filter(pk=s.entitlement_id).exists())
