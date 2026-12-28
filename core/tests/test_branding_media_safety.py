from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.conf import settings
from django.contrib import admin as django_admin

from catalog.models import MediaAsset
from core.models import SystemSetting
from core.settings_helpers import get_system_settings


class BrandingMediaSafetyTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='branding-admin', password='pass', email='branding@example.com', phone='+963900000001'
        )
        self.client.force_login(self.user)

    def tearDown(self):
        get_system_settings.cache_clear()

    def _settings(self, **kwargs):
        get_system_settings.cache_clear()
        setting = SystemSetting.objects.create(system_title_ar='اختبار العلامة', **kwargs)
        get_system_settings.cache_clear()
        return setting

    def _assert_loads(self, path):
        response = self.client.get(path)
        self.assertLess(response.status_code, 500, path)
        return response

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_menu_loads_with_no_branding_media(self):
        self._settings()
        self._assert_loads('/menu/')

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_menu_loads_with_uploaded_logo_and_banner(self):
        with TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                logo = MediaAsset.objects.create(title_ar='شعار', file=SimpleUploadedFile('logo.png', b'logo', content_type='image/png'))
                banner = MediaAsset.objects.create(title_ar='بانر', file=SimpleUploadedFile('banner.png', b'banner', content_type='image/png'))
                self._settings(brand_logo_media=logo, public_menu_banner_media=banner)
                response = self._assert_loads('/menu/')
                self.assertContains(response, logo.safe_url)
                self.assertContains(response, banner.safe_url)

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_menu_loads_with_empty_media_asset(self):
        media = MediaAsset.objects.create(title_ar='فارغ')
        self._settings(brand_logo_media=media, public_menu_banner_media=media)
        response = self._assert_loads('/menu/')
        self.assertEqual(media.safe_url, '')
        self.assertNotContains(response, 'menu-public__logo')

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_staff_pos_loads_with_pos_logo_set(self):
        media = MediaAsset.objects.create(title_ar='رابط POS', external_url='https://example.com/pos.png')
        self._settings(pos_logo_media=media)
        self._assert_loads('/staff/pos/')

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_staff_orders_and_cashier_load_with_branding_media_set(self):
        media = MediaAsset.objects.create(title_ar='رابط شعار', external_url='https://example.com/logo.png')
        self._settings(brand_icon_media=media, brand_logo_media=media)
        self._assert_loads('/staff/orders/')
        self._assert_loads('/staff/cashier/')

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_admin_system_settings_page_loads_with_branding_media(self):
        media = MediaAsset.objects.create(title_ar='خارجي', external_url='https://example.com/logo.png')
        self._settings(brand_logo_media=media, public_menu_banner_media=media, pos_logo_media=media, receipt_logo_media=media)
        self._assert_loads('/admin/core/systemsetting/')

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_invalid_or_missing_branding_media_does_not_500(self):
        missing = MediaAsset.objects.create(title_ar='مفقود', file='products/missing.png')
        invalid = MediaAsset.objects.create(title_ar='غير صالح', external_url='javascript:alert(1)')
        self._settings(brand_logo_media=missing, brand_icon_media=invalid, public_menu_banner_media=missing, pos_logo_media=missing)
        self.assertEqual(missing.safe_url, '')
        self.assertEqual(invalid.safe_url, '')
        for path in ['/menu/', '/staff/pos/', '/staff/orders/', '/staff/cashier/', '/admin/core/systemsetting/']:
            self._assert_loads(path)


class SystemSettingAppearanceSafetyTests(TestCase):
    # Keep persisted malformed samples within the real varchar(20) schema limit.
    # The helper test below still exercises arbitrary Python-side values directly.
    BAD_COLORS = ['', '   ', '###', 'red;url(x)', 'javascript:x', 'نص عربي']
    BAD_SIZES = ['', None, 'large', '-100', '9999', '10px; color:red']

    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='appearance-admin', password='pass', email='appearance@example.com', phone='+963900000002'
        )
        self.client.force_login(self.user)

    def tearDown(self):
        get_system_settings.cache_clear()

    def _setting(self):
        get_system_settings.cache_clear()
        setting = SystemSetting.objects.create(system_title_ar='اختبار المظهر')
        get_system_settings.cache_clear()
        return setting

    def _assert_core_pages_load(self):
        for path in ['/menu/', '/staff/', '/staff/pos/', '/staff/orders/', '/staff/cashier/']:
            with self.subTest(path=path):
                self.assertLess(self.client.get(path).status_code, 500)

    def test_invalid_color_helpers_fallback_to_safe_hex_values(self):
        setting = SystemSetting()
        color_fields = SystemSetting.SAFE_COLOR_DEFAULTS.keys()
        for field in color_fields:
            for value in self.BAD_COLORS:
                with self.subTest(field=field, value=value):
                    setattr(setting, field, value)
                    safe = getattr(setting, f'safe_{field}')
                    self.assertRegex(safe, r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$')
                    self.assertEqual(safe, SystemSetting.SAFE_COLOR_DEFAULTS[field])

    def test_invalid_size_helpers_fallback_or_clamp(self):
        setting = SystemSetting()
        expectations = {
            'border_radius_px': (0, 40),
            'base_font_size_px': (12, 22),
            'heading_font_size_px': (18, 40),
        }
        for field, (minimum, maximum) in expectations.items():
            for value in self.BAD_SIZES:
                with self.subTest(field=field, value=value):
                    setattr(setting, field, value)
                    safe = getattr(setting, f'safe_{field}')
                    self.assertGreaterEqual(safe, minimum)
                    self.assertLessEqual(safe, maximum)

    def test_invalid_choice_helpers_fallback(self):
        setting = SystemSetting(card_style='wrong', public_menu_layout='wrong', mobile_product_density='wrong', product_image_ratio='wrong')
        self.assertEqual(setting.safe_card_style, SystemSetting.CardStyle.SOFT)
        self.assertEqual(setting.safe_public_menu_layout, SystemSetting.PublicMenuLayout.COMFORTABLE)
        self.assertEqual(setting.safe_mobile_product_density, SystemSetting.MobileProductDensity.COMPACT)
        self.assertEqual(setting.safe_product_image_ratio, SystemSetting.ProductImageRatio.FOUR_THREE)
        self.assertEqual(setting.safe_product_image_ratio_css, '4 / 3')

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_pages_load_with_invalid_db_color_values(self):
        setting = self._setting()
        for index, field in enumerate(SystemSetting.SAFE_COLOR_DEFAULTS.keys()):
            setattr(setting, field, self.BAD_COLORS[index % len(self.BAD_COLORS)])
        setting.save(update_fields=list(SystemSetting.SAFE_COLOR_DEFAULTS.keys()))
        get_system_settings.cache_clear()
        self._assert_core_pages_load()

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_pages_load_with_invalid_db_choices(self):
        setting = self._setting()
        SystemSetting.objects.filter(pk=setting.pk).update(card_style='wrong', public_menu_layout='wrong', mobile_product_density='wrong', product_image_ratio='wrong')
        get_system_settings.cache_clear()
        self._assert_core_pages_load()


class SystemSettingCustomFontTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='font-admin', password='pass', email='font@example.com', phone='+963900000004'
        )
        self.client.force_login(self.user)

    def tearDown(self):
        get_system_settings.cache_clear()

    def _settings(self, **kwargs):
        get_system_settings.cache_clear()
        setting = SystemSetting.objects.create(system_title_ar='اختبار الخط', **kwargs)
        get_system_settings.cache_clear()
        return setting

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_menu_without_custom_font_uses_default_stack(self):
        self._settings()
        response = self.client.get('/menu/')
        self.assertLess(response.status_code, 500)
        self.assertNotContains(response, 'HubCustomFont')
        self.assertNotContains(response, '\\u002D')

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_custom_font_uses_fixed_internal_css_family(self):
        with TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                setting = self._settings(custom_font_name='MadaniArabicDEMO-Regular')
                setting.custom_font_file.save(
                    'MadaniArabicDEMO-Regular.otf',
                    SimpleUploadedFile('MadaniArabicDEMO-Regular.otf', b'OTTO\x00font', content_type='font/otf'),
                    save=True,
                )
                get_system_settings.cache_clear()

                for path in ['/menu/', '/staff/pos/', '/staff/orders/', '/staff/cashier/']:
                    with self.subTest(path=path):
                        response = self.client.get(path)
                        self.assertEqual(response.status_code, 200)
                        content = response.content.decode(response.charset or 'utf-8')
                        self.assertIn('font-family:"HubCustomFont"', content)
                        self.assertIn('--hub-font-body:"HubCustomFont",Tahoma,"Noto Sans Arabic","Segoe UI",Arial,sans-serif', content)
                        self.assertLess(content.index('css/hub.css'), content.index('--hub-font-body:"HubCustomFont"'))
                        # The uploaded filename is expected to appear in the media URL;
                        # only the CSS family itself must stay fixed and non-user-controlled.
                        self.assertIn('/media/system/fonts/MadaniArabicDEMO-Regular.otf', content)
                        self.assertNotIn('font-family:"MadaniArabicDEMO', content)
                        self.assertNotIn('\\u002D', content)

    def test_custom_font_prefers_uploaded_woff2_with_same_stem(self):
        with TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                setting = self._settings(custom_font_name='BrandFont')
                setting.custom_font_file.save(
                    'BrandFont.otf',
                    SimpleUploadedFile('BrandFont.otf', b'OTTO\x00font', content_type='font/otf'),
                    save=True,
                )
                setting.custom_font_file.storage.save(
                    'system/fonts/BrandFont.woff2',
                    SimpleUploadedFile('BrandFont.woff2', b'wOF2font', content_type='font/woff2'),
                )
                get_system_settings.cache_clear()

                response = self.client.get('/menu/')
                content = response.content.decode(response.charset or 'utf-8')
                self.assertIn('/media/system/fonts/BrandFont.woff2', content)
                self.assertIn('format("woff2")', content)

    def test_base_ui_selectors_use_font_variable_without_late_hardcoded_overrides(self):
        css = (settings.BASE_DIR / 'static/css/hub.css').read_text()
        required_selectors = (
            'html', 'body', 'button', 'input', 'textarea', 'select', '.hub-app', '.hub-page', '.hub-container', '.hub-card', '.card',
            '.menu-product-card', '.staff-pos', '.staff-pos__catalog-tools', '.staff-pos__cart', '.menu-section-chip', '.menu-option-chip',
            '.print-sheet', '.receipt-print', '.thermal-print',
        )
        font_rule = css.split('font-family:var(--hub-font-body)', 1)[0]
        for selector in required_selectors:
            self.assertIn(selector, font_rule)
        for forbidden in (
            'body{margin:0;background:var(--hub-bg);color:var(--hub-text);font-family:',
            '.staff-pos{padding-bottom:7rem;font-family:',
            '.menu-product-card{display:grid;gap:var(--space-2);font-family:',
        ):
            self.assertNotIn(forbidden, css)

    def test_font_media_files_are_served_with_font_mime_types(self):
        cases = {
            'font.woff2': 'font/woff2',
            'font.woff': 'font/woff',
            'font.otf': 'font/otf',
            'font.ttf': 'font/ttf',
        }
        with TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                for filename, content_type in cases.items():
                    path = Path(settings.MEDIA_ROOT) / 'system' / 'fonts' / filename
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b'font')
                    response = self.client.get(f'/media/system/fonts/{filename}')
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response['Content-Type'], content_type)
                    self.assertEqual(b"".join(response.streaming_content), b"font")

    def test_admin_branding_preview_includes_active_font_sample(self):
        setting = self._settings()
        model_admin = __import__('core.admin', fromlist=['SystemSettingAdmin']).SystemSettingAdmin(SystemSetting, django_admin.site)
        preview = str(model_admin.branding_preview(setting))
        self.assertIn('معاينة الخط النشط', preview)
        self.assertIn('font-family:var(--hub-font-body)', preview)

    @override_settings(DEBUG_PROPAGATE_EXCEPTIONS=True, ALLOWED_HOSTS=['testserver'])
    def test_missing_custom_font_file_does_not_500_or_emit_custom_family(self):
        setting = self._settings(custom_font_name='MissingFont', custom_font_file='system/fonts/missing-font.otf')
        self.assertEqual(setting.safe_custom_font_url, '')
        response = self.client.get('/menu/')
        self.assertLess(response.status_code, 500)
        self.assertNotContains(response, 'HubCustomFont')
