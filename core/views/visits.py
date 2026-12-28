import logging
import uuid
from urllib.parse import urljoin

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.models import (
    ActivityLog,
    HubVisit,
    InternetEntitlement,
    InternetNetworkOperation,
    InternetPackage,
    InternetSession,
    TableArea,
)
from core.services.hotspot_connect import (
    build_hotspot_login_payload,
    build_session_hotspot_login_payload,
    one_tap_connect_configured,
    one_tap_session_connect_configured,
)
from core.services.internet_access import end_usage_session
from core.services.manual_internet import desk_enabled, finish_manual_session, session_row
from core.services.internet_internal_access import INTERNAL_ORIGINS
from core.services.network_operations import enqueue_network_operation, process_network_operation
from core.services.qr_codes import qr_svg_response
from core.services.visit_internet import (
    customer_packages,
    finalize_visit_metered_session,
    metered_customer_error,
    metered_network_activated_at,
    prepare_visit_metered_session_network,
    self_service_enabled,
    usable_visit_entitlements,
)
from core.services.visit_internet_devices import (
    active_browser_session,
    has_active_metered_session,
    browser_session_queryset,
    create_visit_internet_sale_and_start,
    start_existing_visit_entitlement,
    start_visit_metered_session,
)
from core.services.visits import (LEGACY_INTERNAL_STAFF_VISIT_NOTE, issue_visit_credential,
    resolve_visit_credential, set_visit_cookie)
from core.settings_helpers import get_system_settings
from members.benefits import resolve_internet_price
from members.services import resolve_member_from_request
from internet.guest_wifi import (
    pause_guest_wifi_session,
    prepare_guest_wifi_session_network,
    restore_guest_wifi_after_fast,
)
from internet.models import GuestWifiGrant
from internet.session_network_backends import DISCONNECTED

logger = logging.getLogger(__name__)


def _error_text(error):
    if isinstance(error, ValidationError):
        return next(iter(error.messages), 'تعذر بدء الإنترنت. يمكنك طلب المساعدة من الفريق.')
    return 'تعذر بدء الإنترنت. يمكنك طلب المساعدة من الفريق.'


def _decorate_session_network_state(session):
    session.network_ready = bool(
        session.entitlement_id
        or session.network_provider != InternetSession.NetworkProvider.MIKROTIK
        or metered_network_activated_at(session) is not None
    )
    session.one_tap_connect_available = bool(
        one_tap_connect_configured(session.entitlement)
        if session.entitlement_id
        else one_tap_session_connect_configured(session)
    )
    return session


def _internet_context(visit=None, member=None, credential=None, staff_user=None):
    from core.services.fast_internet_approval import approval_context
    packages = customer_packages(member)
    for package in packages:
        package.customer_price_syp = int(resolve_internet_price(member, package)[0])
    entitlements = (
        usable_visit_entitlements(visit, staff_user=staff_user)
        if visit else InternetEntitlement.objects.none()
    )
    sessions = list(
        browser_session_queryset(credential)
        .select_related('entitlement', 'package')
        .order_by('-start_time')
    ) if visit and credential else []
    for session in sessions:
        _decorate_session_network_state(session)
    return {
        **approval_context(credential),
        'internet_packages': packages,
        'internet_entitlements': entitlements,
        'internet_sessions': sessions,
        'internet_request_key': uuid.uuid4(),
    }


def current_visit(request):
    """Canonical customer Session screen: bill, orders and this device's Internet."""
    manual = desk_enabled()
    system_settings = get_system_settings()
    if not system_settings.customer_visits_enabled:
        return redirect('menu_public')
    credential = resolve_visit_credential(request)
    if not credential:
        return redirect('menu_public')
    visit = credential.visit
    if visit.notes == LEGACY_INTERNAL_STAFF_VISIT_NOTE:
        return redirect('staff_home' if request.user.is_authenticated else 'menu_public')
    orders = visit.orders.exclude(status='cancelled').prefetch_related(
        'items', 'discounts', 'payments').order_by('-created_at', '-id')
    table_entry_url = (
        reverse('menu_table', kwargs={'qr_token': visit.table.qr_token})
        if visit.table_id else reverse('menu_public')
    )
    # Once welcome/account selection is complete, the table URL itself is Menu.
    menu_url = table_entry_url
    active_internet_session = active_browser_session(credential)
    if active_internet_session:
        from core.internet_billing import meter_quote
        _decorate_session_network_state(active_internet_session)
        active_internet_session.meter_quote = meter_quote(active_internet_session)
    internet_enabled = self_service_enabled(system_settings)
    internet_identity_required = bool(
        not visit.table_id and not (visit.guest_name and visit.guest_phone)
        and not (visit.member_id and visit.member.name_ar and visit.member.phone)
    )
    context = {
        'visit': visit,
        'orders': orders,
        'menu_url': menu_url,
        'table_entry_url': table_entry_url,
        'active_internet_session': active_internet_session,
        'can_request_bill': visit.remaining_syp > 0 or has_active_metered_session(credential),
        'show_checkout_qr': bool(
            orders.exists()
            or (
                active_internet_session
                and active_internet_session.billing_mode != InternetSession.BillingMode.FREE
            )
        ),
        'internet_self_service_enabled': internet_enabled,
        'internet_identity_required': internet_identity_required,
        'focus_internet': internet_enabled and request.GET.get('focus') == 'internet',
    }
    if manual:
        from django.utils import timezone
        from core.services.fast_internet_approval import approval_context
        context.update(approval_context(credential))
        context['manual_desk'] = True
        context['manual_requests'] = internet_enabled
        context['internet_self_service_enabled'] = True
        context['internet_metered_rate_syp'] = system_settings.default_rate_per_hour_syp
        if active_internet_session:
            context['manual_row'] = session_row(active_internet_session, timezone.now())
    elif internet_enabled:
        context.update(_internet_context(
            visit,
            visit.member,
            credential,
            request.user if request.user.is_authenticated else None,
        ))
        metered_error = metered_customer_error(system_settings, visit.member)
        context.update({
            'internet_metered_available': not metered_error,
            'internet_metered_unavailable_reason': metered_error or '',
            'internet_metered_rate_syp': int(system_settings.default_rate_per_hour_syp or 0),
            'internet_metered_minimum_minutes': int(system_settings.default_minimum_minutes or 0),
            'internet_metered_requires_phone': bool(
                system_settings.require_phone_for_guest_session and visit.member_id is None
            ),
        })
    return render(request, 'menu/current_visit.html', context)


def _absolute_destination(request, path):
    base = (getattr(settings, 'PUBLIC_BASE_URL', '') or '').strip()
    if base:
        return urljoin(base.rstrip('/') + '/', path.lstrip('/'))
    return request.build_absolute_uri(path)


def _current_visit_destination(request):
    return _absolute_destination(request, reverse('current_visit'))


def _start_destination(request, table):
    if request.POST.get('next') == 'menu' and table:
        return _absolute_destination(
            request,
            reverse('menu_table', kwargs={'qr_token': table.qr_token})
            + '?internet_started=1',
        )
    return _current_visit_destination(request)


def _render_hotspot_relay_response(request, payload, *, raw_cookie=None):
    response = render(request, 'menu/hotspot_connect.html', payload)
    response['Cache-Control'] = 'no-store, private, max-age=0'
    response['Pragma'] = 'no-cache'
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Robots-Tag'] = 'noindex, nofollow, noarchive'
    response['Content-Security-Policy'] = (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        f"form-action {payload['login_origin']}; base-uri 'none'; frame-ancestors 'none'"
    )
    return set_visit_cookie(response, raw_cookie) if raw_cookie else response


def _hotspot_relay_response(request, session, *, destination_url, raw_cookie=None):
    """Render the no-store RouterOS POST relay for an authorized customer session."""
    if session.entitlement_id:
        payload = build_hotspot_login_payload(
            session.entitlement,
            destination_url=destination_url,
        )
    else:
        payload = build_session_hotspot_login_payload(
            session,
            destination_url=destination_url,
        )

    ActivityLog.objects.create(action='visit.internet_connect_relay_issued', details={
        'visit_id': session.visit_id,
        'session_id': session.pk,
        'entitlement_id': session.entitlement_id,
        'network_provider': session.network_provider,
    })
    return _render_hotspot_relay_response(request, payload, raw_cookie=raw_cookie)


def _entitlement_hotspot_relay_response(request, entitlement, *, destination_url, actor=None):
    """Relay a reusable entitlement without manufacturing a customer HubVisit."""
    payload = build_hotspot_login_payload(
        entitlement,
        destination_url=destination_url,
    )
    ActivityLog.objects.create(
        actor=actor,
        action='internet.internal_hotspot_relay_issued',
        details={
            'entitlement_id': entitlement.pk,
            'origin_type': entitlement.origin_type,
            'network_backend': entitlement.network_backend,
        },
    )
    return _render_hotspot_relay_response(request, payload)


def current_visit_checkout_qr(request):
    """QR for the cashier to open this browser-bound aggregate visit."""
    system_settings = get_system_settings()
    if not system_settings.customer_visits_enabled:
        return redirect('menu_public')
    credential = resolve_visit_credential(request, touch=False)
    if not credential:
        return redirect('menu_public')
    visit = credential.visit
    cashier_path = reverse(
        'staff_cashier_order',
        kwargs={'public_code': visit.public_code},
    )
    response = qr_svg_response(_absolute_destination(request, cashier_path))
    response['Cache-Control'] = 'no-store, private, max-age=0'
    response['Pragma'] = 'no-cache'
    response['X-Robots-Tag'] = 'noindex, nofollow, noarchive'
    return response


@require_POST
def visit_internet_purchase_start(request):
    if desk_enabled():
        messages.info(request, 'يبدأ الموظف الجلسة بعد تأكيد الاتصال.')
        return redirect('wifi_entry')
    system_settings = get_system_settings()
    if not self_service_enabled(system_settings):
        messages.error(request, 'خدمة الإنترنت الذاتية غير متاحة حالياً.')
        return redirect('menu_public')
    raw_cookie = None
    try:
        mode = request.POST.get('mode', 'package').strip()
        table = (
            TableArea.objects.filter(qr_token=request.POST.get('table')).first()
            if request.POST.get('table') else None
        )
        credential = resolve_visit_credential(request)
        member_context = resolve_member_from_request(request)
        if credential is None and table is not None:
            return redirect(reverse('menu_table', kwargs={'qr_token': table.qr_token}) + '?choose=1')
        package = None
        session = None
        metered_created = False
        if mode != 'metered':
            package = get_object_or_404(
                InternetPackage,
                public_code=request.POST.get('package'),
            )

        with transaction.atomic():
            if credential:
                visit = credential.visit
                if table and visit.table_id != table.pk:
                    raise ValidationError('الجلسة مرتبطة بطاولة أخرى. يرجى طلب المساعدة من الفريق.')
            else:
                # A table location must not select an existing bill on its own.
                raise ValidationError('اختر حساب الطاولة أولاً قبل بدء الإنترنت.')

            member = visit.member
            if member_context and visit.member_id is None:
                visit.member = member = member_context.member
                visit.save(update_fields=['member', 'updated_at'])
                ActivityLog.objects.create(action='visit.member_auto_attached', details={
                    'visit_id': visit.pk,
                    'member_id': member.pk,
                })
            elif member_context and visit.member_id != member_context.member.pk:
                raise ValidationError('تعذر مطابقة العضوية. يرجى طلب المساعدة من الفريق.')

            if mode == 'metered':
                session, metered_created = start_visit_metered_session(
                    visit=visit,
                    credential=credential,
                    member=member,
                    guest_name=request.POST.get('guest_name', ''),
                    guest_phone=request.POST.get('guest_phone', ''),
                )
            else:
                _entitlement, session, _created = create_visit_internet_sale_and_start(
                    visit=visit,
                    credential=credential,
                    package=package,
                    request_key=request.POST.get('request_key', ''),
                    member=member,
                    guest_name=request.POST.get('guest_name', ''),
                    guest_phone=request.POST.get('guest_phone', ''),
                )

        network_ready = True
        if mode == 'metered':
            # Never contact the router from inside the commercial transaction.
            if metered_created or session.network_provider == InternetSession.NetworkProvider.MIKROTIK:
                network_ready = prepare_visit_metered_session_network(session)
            if network_ready:
                messages.success(request, 'بدأ الإنترنت حسب الوقت. يبدأ الاحتساب من لحظة جاهزية الشبكة.')
            else:
                messages.warning(
                    request,
                    'يجري تجهيز اتصال الإنترنت. لن يبدأ احتساب الوقت قبل أن تصبح الشبكة جاهزة.',
                )
        else:
            messages.success(request, 'بدأت جلسة الإنترنت.')

        # The successful path remains one customer action: provision, then relay the
        # initiating browser into its own RouterOS identity.
        can_relay = bool(
            session
            and network_ready
            and (
                one_tap_connect_configured(session.entitlement)
                if session.entitlement_id
                else one_tap_session_connect_configured(session)
            )
        )
        if can_relay:
            try:
                return _hotspot_relay_response(
                    request,
                    session,
                    destination_url=_start_destination(request, table),
                    raw_cookie=raw_cookie,
                )
            except Exception:
                logger.exception(
                    'Automatic customer HotSpot relay failed for session_id=%s',
                    session.pk,
                )
                messages.warning(
                    request,
                    'بدأت جلسة الإنترنت، لكن تعذر الاتصال التلقائي. يمكنك إعادة الاتصال من صفحة جلستك.',
                )

        if request.POST.get('next') == 'menu' and table:
            target = (
                reverse('menu_table', kwargs={'qr_token': table.qr_token})
                + '?internet_started=1'
            )
            response = redirect(target)
        else:
            response = redirect('current_visit')
        return set_visit_cookie(response, raw_cookie) if raw_cookie else response
    except (ValidationError, InternetPackage.DoesNotExist) as exc:
        messages.error(request, _error_text(exc))
        return redirect(request.META.get('HTTP_REFERER') or reverse('menu_public'))
    except Exception:
        logger.exception('Customer visit Internet purchase/start failed')
        messages.error(request, 'تعذر بدء الإنترنت. يمكنك طلب المساعدة من الفريق.')
        return redirect(request.META.get('HTTP_REFERER') or reverse('menu_public'))


@require_POST
def visit_internet_entitlement_start(request, public_code):
    if desk_enabled():
        messages.info(request, 'يبدأ الموظف الجلسة بعد تأكيد الاتصال.')
        return redirect('wifi_entry')
    if not self_service_enabled(get_system_settings()):
        messages.error(request, 'خدمة الإنترنت الذاتية غير متاحة حالياً.')
        return redirect('menu_public')
    credential = resolve_visit_credential(request)
    if not credential:
        messages.error(request, 'الجلسة مغلقة.')
        return redirect('menu_public')
    try:
        entitlement = get_object_or_404(
            InternetEntitlement,
            public_code=public_code,
        )
        staff_user = request.user if request.user.is_authenticated else None
        session, _created = start_existing_visit_entitlement(
            visit=credential.visit,
            credential=credential,
            entitlement=entitlement,
            actor=staff_user,
            staff_user=staff_user,
        )
        messages.success(request, 'بدأت جلسة الإنترنت.')
        if one_tap_connect_configured(entitlement):
            return _hotspot_relay_response(
                request,
                session,
                destination_url=_current_visit_destination(request),
            )
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
    except Exception:
        logger.exception('Customer entitlement HotSpot relay failed')
        messages.warning(request, 'بدأت جلسة الإنترنت، لكن تعذر الاتصال التلقائي.')
    return redirect('current_visit')


@require_POST
def visit_internet_session_connect(request, public_code):
    """Relay only this browser's authorized RouterOS HotSpot identity."""
    if desk_enabled():
        messages.info(request, 'يبدأ الموظف الجلسة بعد تأكيد الاتصال.')
        return redirect('wifi_entry')
    if not self_service_enabled(get_system_settings()):
        messages.error(request, 'خدمة الإنترنت الذاتية غير متاحة حالياً.')
        return redirect('menu_public')
    credential = resolve_visit_credential(request)
    if not credential:
        messages.error(request, 'الجلسة مغلقة.')
        return redirect('menu_public')
    session = get_object_or_404(
        browser_session_queryset(credential).select_related('entitlement'),
        public_code=public_code,
        status=InternetSession.Status.ACTIVE,
    )
    try:
        return _hotspot_relay_response(
            request,
            session,
            destination_url=_current_visit_destination(request),
        )
    except Exception as exc:
        logger.warning(
            'Customer HotSpot relay unavailable for session_id=%s entitlement_id=%s',
            session.pk,
            session.entitlement_id,
        )
        messages.error(request, _error_text(exc))
        return redirect('current_visit')


@require_POST
def visit_internet_session_stop(request, public_code):
    manual = desk_enabled()
    if not manual and not self_service_enabled(get_system_settings()):
        messages.error(request, 'خدمة الإنترنت الذاتية غير متاحة حالياً.')
        return redirect('menu_public')
    credential = resolve_visit_credential(request)
    if not credential:
        messages.error(request, 'الجلسة مغلقة.')
        return redirect('menu_public')
    session = get_object_or_404(
        browser_session_queryset(credential),
        public_code=public_code,
        status=InternetSession.Status.ACTIVE,
    )
    if session.manual_start_key:
        try:
            finish_manual_session(session)
        except ValidationError as error:
            messages.error(request, _error_text(error))
        else:
            messages.success(request, 'انتهى احتساب الجلسة. افصل جهازك عن الشبكة وأبلغ الموظف.')
        return redirect('current_visit')
    if manual:
        messages.info(request, 'راجع الموظف لإنهاء هذه الجلسة السابقة.')
        return redirect('current_visit')
    is_basic = GuestWifiGrant.objects.filter(session_id=session.pk).exists()
    fast_network_cleared = True
    try:
        if is_basic:
            ended = pause_guest_wifi_session(session, reason='customer_stopped_basic')
            message = 'تم إيقاف الإنترنت الأساسي. يبقى رصيدك غير المستخدم متاحاً اليوم.'
        elif session.entitlement_id:
            ended = end_usage_session(session)
            if session.entitlement.origin_type in INTERNAL_ORIGINS:
                message = 'تم إيقاف استخدام إنترنت الفريق على هذا الجهاز. تبقى المنحة الداخلية متاحة ضمن حدودها.'
            else:
                message = 'تم إيقاف استخدام الإنترنت. وقت الباقة المحددة غير المستخدم لا يُستعاد.'
            operation = enqueue_network_operation(
                session.entitlement,
                InternetNetworkOperation.Operation.DEAUTHENTICATE,
                reason='customer stopped fast Internet',
                idempotency_key=f'internet-session:{session.pk}:customer-stop-deauthenticate',
                process_after_commit=False,
            )
            fast_network_cleared = process_network_operation(operation)
        else:
            ended = finalize_visit_metered_session(session)
            if (
                ended.status == InternetSession.Status.CANCELLED
                and ended.lifecycle_end_reason == 'network_not_activated'
            ):
                message = 'أُلغيت جلسة الإنترنت دون أي احتساب لأن تجهيز الشبكة لم يكتمل.'
            else:
                message = (
                    f'تم إنهاء الإنترنت. أضيف {int(ended.payable_total_syp or 0)} ل.س '
                    'إلى حساب جلستك.'
                )
            if session.network_provider == InternetSession.NetworkProvider.MIKROTIK:
                ended.refresh_from_db(fields=['network_status'])
                fast_network_cleared = ended.network_status == DISCONNECTED
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
        return redirect('current_visit')
    ActivityLog.objects.create(action='visit.internet_session_ended', details={
        'visit_id': credential.visit_id,
        'session_id': ended.pk,
        'entitlement_id': ended.entitlement_id,
    })
    messages.success(request, message)
    if is_basic:
        return redirect('wifi_entry')

    if not fast_network_cleared:
        messages.warning(
            request,
            'انتهت الجلسة في هَبّ، لكن الراوتر لم يؤكد قطع الاتصال بعد. سيعيد عامل الشبكة المحاولة تلقائياً.',
        )
        return redirect('wifi_entry')

    try:
        restored, _created = restore_guest_wifi_after_fast(
            request=request,
            credential=credential,
            member_context=resolve_member_from_request(request),
        )
    except ValidationError as exc:
        messages.warning(request, _error_text(exc))
        restored = None
    except Exception:
        logger.exception('Basic Wi-Fi restore failed after fast session_id=%s', session.pk)
        restored = None

    if restored:
        network_ready = prepare_guest_wifi_session_network(restored)
        if network_ready and one_tap_session_connect_configured(restored):
            messages.success(request, 'تمت إعادة الإنترنت الأساسي المتبقي لهذا الجهاز.')
            try:
                return _hotspot_relay_response(
                    request,
                    restored,
                    destination_url=_absolute_destination(request, reverse('wifi_entry')),
                )
            except Exception:
                logger.exception(
                    'Basic HotSpot relay failed after fast session_id=%s', session.pk,
                )
        messages.warning(request, 'يجري تجهيز عودة الإنترنت الأساسي. أعد الاتصال من بوابة هَبّ.')
    else:
        messages.info(request, 'يمكنك إدخال رمز المكان لتفعيل الإنترنت الأساسي، أو متابعة الطلب من المنيو.')
    return redirect('wifi_entry')
