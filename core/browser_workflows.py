"""Run with manage.py test core.browser_workflows after installing Playwright."""
from io import StringIO
import os
from urllib.parse import urlparse

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.models import SystemSetting


@override_settings(PUBLIC_HOMEPAGE_ENABLED=True, PUBLIC_JOURNEY_METRICS=False)
class BrowserWorkflows(TestCase):
    def test_mobile_manual_internet(self):
        from datetime import timedelta
        import uuid
        from django.utils import timezone
        from playwright.sync_api import expect, sync_playwright
        from core.models import InternetPackage, InternetSession
        from core.settings_helpers import get_system_settings

        get_system_settings.cache_clear()
        self.addCleanup(get_system_settings.cache_clear)
        SystemSetting.objects.create(manual_internet_enabled=True, customer_visits_enabled=True,
                                     customer_internet_self_service_enabled=True)
        staff = Client()
        staff.force_login(get_user_model().objects.create_user(
            username='desk-manager', role='admin', phone='0999119901',
        ))
        package = InternetPackage.objects.create(name_ar='باقة الزوار', price_syp=5000,
                                                  session_minutes_limit=60)
        url = reverse('staff_internet')
        response = staff.post(url, {'key': str(uuid.uuid4()), 'mode': 'package',
                                    'package': package.pk, 'guest_name': 'ليلى', 'confirmed': 'on'})
        self.assertEqual(response.status_code, 302)
        session = InternetSession.objects.get()
        html = staff.get(url).content
        InternetSession.objects.filter(pk=session.pk).update(authorized_until=timezone.now()-timedelta(seconds=5))
        update = staff.get(url, {'panel': 'active'}).content
        screens = [('manual', url, html)]
        for name, args in [('manual_internet_settings', []), ('manual_package_add', []),
                           ('staff_internet_end', [session.pk]), ('wifi_entry', [])]:
            path = reverse(name, args=args)
            client = Client() if name == 'wifi_entry' else staff
            screens.append((name, path, client.get(path).content))

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_EXECUTABLE'))
            for name, path, page_html in screens:
                self.check_page(browser, name, path, page_html)
            page = browser.new_page(viewport={'width': 360, 'height': 800})
            page.set_default_timeout(5000)
            offline = False

            def serve(route):
                uri = urlparse(route.request.url)
                if uri.path.startswith('/static/'):
                    asset = finders.find(uri.path[len('/static/'):])
                    if asset:
                        return route.fulfill(path=asset)
                if uri.path == url and not offline:
                    return route.fulfill(body=update if uri.query else html, content_type='text/html; charset=utf-8')
                return route.abort()

            page.route('**/*', serve)
            page.goto('http://testserver' + url)
            page.locator('#id_guest_name').fill('رامي')
            page.locator('#id_confirmed').check()
            page.locator('#id_mode').select_option('pass')
            expect(page.locator('#id_voucher')).to_be_visible()
            expect(page.locator('#id_package')).to_be_disabled()
            expect(page.locator('#id_confirmed')).not_to_be_checked()
            page.locator('[data-refresh]').click()
            expect(page.locator('[data-manual-panel]')).to_contain_text('انتهى الوقت المسموح')
            expect(page.locator('#id_guest_name')).to_have_value('رامي')
            offline = True
            page.locator('[data-refresh]').click()
            expect(page.locator('[data-manual-status]')).to_contain_text('الأوقات المعروضة قديمة')
            browser.close()

    def pages(self):
        call_command('bootstrap_masharib', stdout=StringIO())
        config = SystemSetting.objects.first() or SystemSetting.objects.create()
        config.public_menu_layout = 'compact_list'
        config.save(update_fields=['public_menu_layout'])
        cases = {
            'guest': ['menu_public', 'dashboard'],
            'waiter': ['staff_home', 'staff_pos'],
            'cashier': ['staff_home', 'staff_cashier'],
            'kitchen': ['staff_home', 'staff_kitchen'],
            'admin': ['staff_home', 'staff_internet', 'staff_weekly_review'],
        }
        for index, (role, routes) in enumerate(cases.items()):
            client = Client()
            if role != 'guest':
                user = get_user_model().objects.create_user(
                    username=f'viewport-{role}', role=role, phone=f'95281003{index}',
                )
                client.force_login(user)
            for name in routes:
                url = reverse(name)
                response = client.get(url, follow=True)
                self.assertEqual(response.status_code, 200, (role, name))
                self.assertFalse(response.redirect_chain, (role, name, response.redirect_chain))
                yield role, name, url, response.content

    def test_guest_and_role_screens(self):
        from playwright.sync_api import sync_playwright
        pages = list(self.pages())
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_EXECUTABLE'))
            for role, name, url, html in pages:
                with self.subTest(role=role, name=name):
                    self.check_page(browser, name, url, html)
            browser.close()

    def check_page(self, browser, name, url, html):
        from playwright.sync_api import expect
        def local_only(route):
            path = urlparse(route.request.url).path
            if path.startswith('/static/'):
                file = finders.find(path[len('/static/'):])
                if file:
                    return route.fulfill(path=file)
            if path == url and route.request.resource_type == 'document':
                return route.fulfill(body=html, content_type='text/html; charset=utf-8')
            route.abort()

        page = browser.new_page(reduced_motion='reduce')
        page.set_default_timeout(4000)
        page.route('**/*', local_only)
        page.goto('http://testserver' + url)
        page.evaluate('document.fonts.ready')
        for width in (320, 360, 390, 430, 768, 1024, 1280):
            page.set_viewport_size({'width': width, 'height': 844})
            page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
            extent = page.evaluate('document.documentElement.scrollWidth')
            if extent > width:
                errors = page.evaluate("""() => [...document.querySelectorAll('body *')].filter(el =>
                    el.getBoundingClientRect().left < -1 || el.getBoundingClientRect().right > innerWidth+1)
                    .slice(0, 8).map(el => [el.className, el.getBoundingClientRect().left])""")
                self.fail(f'{name} viewport {width}, content {extent}, out of bounds {errors}')
        if name == 'staff_weekly_review':
            page.locator('details:has([data-pilot]) > summary').click()
            fields = page.locator('[data-pilot] input')
            for index, value in enumerate(['200', '30', '10', '20', '50', '3']):
                fields.nth(index).fill(value)
            expect(page.locator('[data-pilot] output')).to_contain_text('50 ل.س للساعة')
            fields.last.fill('0')
            expect(page.locator('[data-pilot] output')).to_contain_text('أكمل البيانات')
        if name == 'staff_home':
            page.set_viewport_size({'width': 320, 'height': 844})
            page.locator('.staff-account-menu > summary').click()
            panel = page.locator('.staff-account-menu__panel').bounding_box()
            self.assertGreaterEqual(panel['x'], 0)
            self.assertLessEqual(panel['x'] + panel['width'], 320)
        if name == 'dashboard':
            expect(page.locator('.ph-hero__intro .ph-button').first).to_have_attribute('href', '/menu/')
        if name in ('staff_pos', 'menu_public'):
            page.set_viewport_size({'width': 390, 'height': 844})
            search = page.locator('[data-pos-search]:visible').first
            cards = page.locator('[data-product-card]:visible')
            before = cards.count()
            self.assertGreater(before, 1)
            if name == 'menu_public':
                search.fill('ثلج')
                self.assertGreater(cards.count(), 0)
                self.assertLess(cards.count(), before)
            search.fill('zzzzxyz')
            expect(cards).to_have_count(0)
            expect(page.locator('[data-search-empty]')).to_be_visible()
            page.locator('[data-reset-search]').click()
            expect(cards).to_have_count(before)
            if name == 'menu_public':
                self.check_cart(page, cards, search)
        page.close()

    def check_cart(self, page, cards, search):
        from playwright.sync_api import expect
        cards.first.click()
        page.locator('[data-add-to-cart]:visible').first.click()
        page.locator('[data-customer-cart]:visible').click()
        line = page.locator('[data-cart-list] li').first
        expect(line).to_be_visible()
        line.locator('[data-action=plus]').click()
        expect(page.locator('[data-cart-list] [aria-label="الكمية"]')).to_have_text('2')
        # Walk ancestors for the opaque surface behind each text node.
        colors = page.locator('[data-cart-list] li, [data-cart-list] button, [data-cart-total], .public-menu-submit').evaluate_all("""
          els => els.map(el => {
            const rgb = color => color.match(/[0-9.]+/g).map(Number);
            function lum(value) {
              const c = rgb(value).slice(0,3).map(n => n/255).map(
                n => n <= .04045 ? n/12.92 : ((n+.055)/1.055)**2.4);
              return .2126*c[0] + .7152*c[1] + .0722*c[2];
            }
            let node = el;
            while (node.parentElement && rgb(getComputedStyle(node).backgroundColor)[3] === 0)
              node = node.parentElement;
            const a = lum(getComputedStyle(el).color), b = lum(getComputedStyle(node).backgroundColor);
            return [el.className, (Math.max(a,b)+.05)/(Math.min(a,b)+.05)];
          })
        """)
        self.assertGreaterEqual(len(colors), 6)
        for label, contrast in colors:
            self.assertGreaterEqual(contrast, 4.5, (label, contrast))
        page.locator('.return-to-menu').click()
        search.fill('zzzzxyz')
        expect(cards).to_have_count(0)
        page.locator('[data-reset-search]').click()
        page.locator('[data-customer-cart]:visible').click()
        expect(page.locator('[data-cart-list] [aria-label="الكمية"]')).to_have_text('2')
        line.locator('[data-action=remove]').click()
        expect(page.locator('[data-cart-list] li')).to_have_count(0)
