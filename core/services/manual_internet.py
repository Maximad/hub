"""Staff-confirmed access. No hardware commands or connectivity inference."""
from datetime import timedelta
from math import ceil

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from accounts.permissions import user_has_capability
from core.internet_billing import can_override_session_total, meter_quote
from core.models import (
    ActivityLog, HubVisit, HubVisitBrowserCredential, InternetEntitlement,
    InternetPackage, InternetSession, Member, Order, Payment, SystemSetting,
)
from core.services.fast_internet_approval import pending_approvals_queryset, review_approval
from core.services.internet_access import (
    activate_entitlement, create_commercial_sale, create_entitlement, end_usage_session, start_usage_session,
)
from core.services.internet_internal_access import INTERNAL_ORIGINS
from core.services.visit_internet import finalize_visit_metered_session
from core.services.visit_internet_devices import bind_session_to_credential
from core.services.visits import LEGACY_INTERNAL_STAFF_VISIT_NOTE
from core.settings_helpers import get_system_settings


def desk_enabled():
    # A worker's cached settings may predate an operator switching modes.
    current = SystemSetting.objects.order_by('-updated_at', '-pk').values_list(
        'manual_internet_enabled', 'updated_at', 'pk',
    ).first()
    cached = get_system_settings()
    if current != ((cached.manual_internet_enabled, cached.updated_at, cached.pk) if cached.pk else None):
        get_system_settings.cache_clear()
    return bool(current and current[0])


def open_visits():
    return HubVisit.objects.filter(status=HubVisit.Status.OPEN).exclude(
        notes=LEGACY_INTERNAL_STAFF_VISIT_NOTE,
    ).select_related('table', 'member')


def packages():
    return InternetPackage.objects.filter(is_active=True, visible_to_staff=True).exclude(
        access_mode=InternetPackage.AccessMode.MEMBERSHIP_CREDIT,
    ).order_by('sort_order', 'name_ar')


def passes():
    now = timezone.now()
    used = InternetSession.objects.filter(entitlement_id=OuterRef('pk'))
    return InternetEntitlement.objects.filter(
        network_backend='manual', status__in=('pending', 'active'),
    ).exclude(origin_type__in=INTERNAL_ORIGINS).exclude(
        Q(access_mode=InternetPackage.AccessMode.TIMED_SESSION) & Exists(used)
    ).exclude(Exists(used.filter(status='active'))).exclude(
        minutes_used__gte=F('total_minutes_allowed'),
    ).exclude(valid_until__lte=now).exclude(valid_from__gt=now).exclude(
        order__status=Order.Status.CANCELLED,
    ).exclude(payment__is_reversed=True).exclude(payment__is_active=False).exclude(
        subscription__remaining_internet_minutes=0, access_mode=InternetPackage.AccessMode.MEMBERSHIP_CREDIT,
    )


def meter_ready(policy):
    return bool(policy.internet_metered_enabled and policy.default_rate_per_hour_syp > 0
                and policy.internet_service_product_id and policy.auto_create_order_for_metered_sessions)


def _require_operator(actor):
    if not user_has_capability(actor, 'members/internet'):
        raise PermissionDenied


def _member_balance(member, actor, at):
    """Resolve unscoped included minutes without inventing a second wallet."""
    from members.benefits import get_internet_benefits
    from members.models import MembershipBenefitRule, MembershipSubscription

    if not member:
        raise ValidationError('اختر العضو صاحب الاشتراك.')
    subscriptions = {
        b.subscription.pk for b in get_internet_benefits(member, at)
        if b.benefit_type == MembershipBenefitRule.BenefitType.INTERNET_MINUTES
        and not b.definition.get('scope_code') and (b.subscription.remaining_internet_minutes or 0) > 0
    }
    if not subscriptions:
        raise ValidationError('لا يوجد رصيد دقائق عام متاح. للأرصدة المخصصة اختر القسيمة.')
    if len(subscriptions) > 1:
        raise ValidationError('يتوفر أكثر من اشتراك. اختر رمز الرصيد المقصود.')
    subscription = MembershipSubscription.objects.select_for_update().get(pk=subscriptions.pop())
    credit = InternetPackage.AccessMode.MEMBERSHIP_CREDIT
    existing = InternetEntitlement.objects.filter(subscription=subscription, access_mode=credit)
    if existing.exists():
        available = list(passes().filter(subscription=subscription, access_mode=credit)[:2])
        if len(available) != 1:
            raise ValidationError('راجع حالة رصيد العضو واختر القسيمة المتاحة له.')
        return available[0]
    package, _ = InternetPackage.objects.get_or_create(
        code='desk-membership-minutes',
        defaults=dict(name_ar='الدقائق المشمولة بالعضوية', price_syp=0, access_mode=credit,
                      member_only=True, guest_allowed=False, visible_to_staff=False, visible_to_customer=False),
    )
    if package.access_mode != credit or package.price_syp:
        raise ValidationError('راجع إعداد باقة دقائق العضوية.')
    return create_entitlement(package, member=member, subscription=subscription,
                              idempotency_key=f'desk-minutes-{subscription.pk}', created_by=actor, purchased_at=at)


def _check_pass(entitlement, visit, member, at, guest_phone):
    if entitlement.member_id != getattr(member, 'pk', None):
        raise ValidationError('اختر العضو صاحب الرصيد أو القسيمة.')
    if entitlement.visit_id and entitlement.visit_id != getattr(visit, 'pk', None):
        if entitlement.visit.status == HubVisit.Status.OPEN:
            raise ValidationError('القسيمة مرتبطة بزيارة أخرى.')
        if not member and (not guest_phone or guest_phone != entitlement.guest_phone):
            raise ValidationError('أدخل هاتف الزائر المسجّل عند شراء الرصيد أو راجع الموظف المسؤول.')
    if entitlement.payment_id and (not entitlement.payment.is_active or entitlement.payment.is_reversed):
        raise ValidationError('الدفع المرتبط بالقسيمة معكوس أو غير فعّال.')
    if entitlement.order_id and entitlement.order.status == Order.Status.CANCELLED:
        raise ValidationError('طلب القسيمة ملغى.')
    if entitlement.valid_from and entitlement.valid_from > at:
        raise ValidationError('لم تبدأ صلاحية الرصيد بعد.')
    if entitlement.valid_until and entitlement.valid_until <= at:
        raise ValidationError('انتهت صلاحية الرصيد.')


@transaction.atomic
def start_manual_session(*, actor, key, confirmed, mode, visit=None, credential_id=None,
                         member=None, guest_name='', guest_phone='', package=None,
                         voucher='', rate=None):
    _require_operator(actor)
    # Serialize the short desk transaction and protect double taps across tills.
    policy = SystemSetting.objects.select_for_update().order_by('-updated_at', '-pk').first()
    if not policy or not policy.manual_internet_enabled:
        raise ValidationError('الإدارة اليدوية غير مفعّلة.')
    if not key or not confirmed:
        raise ValidationError('تأكد من وصول الزبون إلى الإنترنت قبل بدء الوقت.')
    previous = InternetSession.objects.filter(manual_start_key=key).first()
    if previous:
        if previous.started_by_id != actor.pk:
            raise ValidationError('استُخدم رمز العملية. حدّث الصفحة.')
        return previous, False
    if visit:
        visit = open_visits().select_for_update(of=('self',)).filter(pk=visit.pk).first()
        if not visit:
            raise ValidationError('الزيارة مغلقة.')
        if visit.member_id:
            if member and visit.member_id != member.pk:
                raise ValidationError('العضو لا يطابق صاحب الزيارة.')
            member = visit.member
        guest_name = guest_name or visit.guest_name
        guest_phone = guest_phone or visit.guest_phone
    credential = None
    if credential_id:
        credential = pending_approvals_queryset().select_for_update().filter(
            pk=credential_id, visit=visit,
        ).first()
        if not credential:
            raise ValidationError('الطلب غير متاح أو انتهت مهلته. حدّث الصفحة.')
    if member:
        member = Member.objects.select_for_update().get(pk=member.pk)
        guest_name = guest_phone = ''
    if (member and not policy.allow_member_internet_sessions) or (
            not member and not policy.allow_guest_internet_sessions):
        raise ValidationError('هذا النوع من الجلسات غير مفعّل.')
    if not member and not guest_name and not (visit and visit.table_id):
        raise ValidationError('أدخل اسم الزائر أو اختر زيارة لطاولة.')
    if not member and policy.require_phone_for_guest_session and not guest_phone:
        raise ValidationError('رقم الزائر مطلوب.')
    active = InternetSession.objects.filter(status=InternetSession.Status.ACTIVE,
                                             session_type=InternetSession.SessionType.INTERNET)
    if visit and active.filter(visit=visit).exists():
        raise ValidationError('توجد جلسة فعّالة لهذه الزيارة. راجعها قبل بدء جلسة أخرى.')
    if member and active.filter(member=member).exists():
        raise ValidationError('للعضو جلسة فعّالة بالفعل.')
    if not member and guest_phone and active.filter(guest_phone=guest_phone).exists():
        raise ValidationError('توجد جلسة فعّالة لرقم الهاتف هذا.')
    if mode == 'meter' and (not meter_ready(policy) or rate != policy.default_rate_per_hour_syp):
        raise ValidationError('تحقق من سعر الساعة ومنتج الفوترة ثم حدّث الصفحة.')
    if mode in ('meter', 'package') and not visit:
        visit = HubVisit.objects.create(member=member, guest_name=guest_name, guest_phone=guest_phone,
                                        created_by=actor, notes='زيارة من مكتب الإنترنت')
    now = timezone.now()
    if mode in ('package', 'pass', 'membership'):
        if mode == 'package':
            package = packages().select_for_update().filter(pk=getattr(package, 'pk', None)).first()
            if not package:
                raise ValidationError('اختر باقة متاحة.')
            if not member and package.access_mode != InternetPackage.AccessMode.TIMED_SESSION and not guest_phone:
                raise ValidationError('أدخل هاتف الزائر ليستطيع استخدام رصيده في زيارة لاحقة.')
            package.full_clean()
            entitlement = create_commercial_sale(
                package, member=member, guest_name=guest_name, guest_phone=guest_phone,
                visit=visit, actor=actor, payment_method=Payment.Method.UNPAID,
                idempotency_key=f'desk-{key}', manual=True,
            )
            now = timezone.now()
        elif mode == 'membership':
            entitlement = _member_balance(member, actor, now)
        else:
            entitlement = passes().filter(access_code__iexact=voucher).first() if voucher else None
            if not entitlement:
                raise ValidationError('القسيمة غير صالحة أو غير متاحة للاستخدام اليدوي.')
        _check_pass(entitlement, visit, member, now, guest_phone)
        if entitlement.activation_policy == InternetPackage.ActivationPolicy.MANUAL:
            entitlement = activate_entitlement(entitlement, actor=actor, at=now)
        session = start_usage_session(entitlement, actor=actor, visit=visit, at=now)
        if entitlement.subscription_id and entitlement.subscription.ends_at:
            end = entitlement.subscription.ends_at
            if not session.authorized_until or end < session.authorized_until:
                minutes = int((end - now).total_seconds() // 60)
                if minutes <= 0:
                    raise ValidationError('لا توجد دقيقة كاملة قبل نهاية الاشتراك.')
                session.reserved_minutes = session.authorized_minutes = minutes
                session.authorized_until = now + timedelta(minutes=minutes)
        session.manual_start_key = key
        session.save(update_fields=['manual_start_key', 'reserved_minutes', 'authorized_minutes',
                                    'authorized_until', 'updated_at'])
    elif mode in ('meter', 'free'):
        meter = mode == 'meter'
        if not meter and not can_override_session_total(actor):
            raise PermissionDenied
        session = InternetSession.objects.create(
            manual_start_key=key, member=member, visit=visit, started_by=actor,
            guest_name=guest_name, customer_name=guest_name, guest_phone=guest_phone,
            customer_phone=guest_phone, started_at=now, start_time=now,
            billing_mode=InternetSession.BillingMode.OPEN_METERED if meter else InternetSession.BillingMode.FREE,
            manual_service_product_id=policy.internet_service_product_id if meter else None,
            rate_per_hour_syp=policy.default_rate_per_hour_syp if meter else 0,
            minimum_minutes=policy.default_minimum_minutes if meter else 0,
            free_grace_minutes=policy.default_free_grace_minutes if meter else 0,
            minimum_charge_syp=policy.default_minimum_charge_syp if meter else 0,
            rounding_increment_minutes=policy.default_rounding_increment_minutes,
            daily_cap_syp=policy.default_daily_cap_syp if meter else None,
        )
    else:
        raise ValidationError('اختر نوع الجلسة.')
    if credential:
        review_approval(credential_id=credential.pk, actor=actor, decision='approved')
        bind_session_to_credential(session, credential)
    ActivityLog.objects.create(actor=actor, action='internet.manual_started', details={
        'session_id': session.pk, 'visit_id': session.visit_id, 'mode': mode,
        'credential_id': credential_id, 'rate_syp': session.rate_per_hour_syp,
    })
    return session, True


@transaction.atomic
def finish_manual_session(session, *, actor=None, total=None, reason='', at=None):
    if not session.manual_start_key:
        raise ValidationError('هذه الجلسة ليست من مكتب الإنترنت.')
    if actor is not None:
        _require_operator(actor)
    if session.visit_id:
        HubVisit.objects.select_for_update().get(pk=session.visit_id)
    session.refresh_from_db()
    if session.status != InternetSession.Status.ACTIVE:
        return session
    now = timezone.now()
    if at and (at > now or at < session.effective_started_at):
        raise ValidationError('وقت الإنهاء يجب أن يقع بين البدء والآن.')
    if at or total is not None:
        if not actor or not can_override_session_total(actor):
            raise PermissionDenied
        if not reason.strip():
            raise ValidationError('اكتب سبب تصحيح الوقت أو المبلغ.')
    if session.entitlement_id:
        if total is not None:
            raise ValidationError('تتم تسوية الباقات من رصيدها فقط.')
        ended = end_usage_session(session, actor=actor, at=at or now)
    else:
        if total is not None and session.billing_mode != InternetSession.BillingMode.OPEN_METERED:
            raise ValidationError('لا يمكن تغيير مبلغ جلسة مجانية.')
        ended = finalize_visit_metered_session(session, actor=actor, at=at or now,
                                               manual_total=total, override_reason=reason)
    if ended.ended_at == (at or now):
        ActivityLog.objects.create(actor=actor, action='internet.manual_ended', details={
            'session_id': ended.pk, 'reason': reason, 'amount_syp': ended.payable_total_syp,
            'end_time': ended.ended_at.isoformat(), 'order_id': ended.linked_order_id,
        })
    return ended


def session_row(session, now):
    remaining = None
    if session.authorized_until:
        remaining = max(0, ceil((session.authorized_until - now).total_seconds() / 60))
    return {
        'session': session, 'quote': meter_quote(session, at=now), 'remaining': remaining,
        'elapsed': max(0, ceil((now - session.effective_started_at).total_seconds() / 60)),
        'soon': remaining is not None and 0 < remaining <= 5,
        'overdue': remaining == 0,
    }
