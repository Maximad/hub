"""Front-desk tools for venues where staff hand out Wi-Fi access."""
import uuid

from django import forms
from django.contrib import messages
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods

from accounts.permissions import is_owner_or_admin, require_staff_capability
from core.internet_billing import can_override_session_total
from core.models import ActivityLog, InternetPackage, InternetSession, Member, Product, SystemSetting
from core.services.fast_internet_approval import pending_approvals_queryset
from core.services.internet_access import end_usage_session
from core.services.internet_internal_access import INTERNAL_ORIGINS
from core.services.manual_internet import (
    desk_enabled, finish_manual_session, meter_ready, open_visits, packages, passes,
    session_row, start_manual_session,
)


def _error(form, error):
    form.add_error(None, ' '.join(error.messages))


class VisitChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'#{obj.pk} · {obj.table or "بلا طاولة"} · {obj.member or obj.guest_name or "زائر"}'


class PackageChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'{obj.name_ar} · {obj.price_syp:,} ل.س قبل مزايا العضوية'


class StartForm(forms.Form):
    key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)
    rate = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=0)
    credential_id = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=1)
    visit = VisitChoice(queryset=open_visits(), required=False, label='حساب الزيارة',
                        empty_label='حساب مستقل')
    member = forms.ModelChoiceField(queryset=Member.objects.order_by('name_ar'), required=False,
                                    label='العضو', empty_label='زائر أو صاحب الزيارة')
    guest_name = forms.CharField(max_length=120, required=False, label='اسم الزائر')
    guest_phone = forms.CharField(max_length=30, required=False, label='هاتف الزائر')
    mode = forms.ChoiceField(label='الخدمة', choices=[
        ('meter', 'حسب الوقت'), ('package', 'بيع باقة على الحساب وبدء استخدامها'),
        ('membership', 'الدقائق المشمولة بالعضوية'), ('pass', 'استخدام قسيمة أو رصيد محدد'),
        ('free', 'جلسة مجانية'),
    ])
    package = PackageChoice(queryset=packages(), label='الباقة', required=False, empty_label='اختر الباقة')
    voucher = forms.CharField(max_length=12, label='رمز القسيمة أو رصيد العضو', required=False)
    confirmed = forms.BooleanField(label='تأكدت من عمل الإنترنت مع الزبون وشرحت له السعر.',
                                   error_messages={'required': 'تحقق من الاتصال قبل بدء الجلسة.'})

    def __init__(self, *args, actor, policy, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['rate'].initial = policy.default_rate_per_hour_syp
        if not can_override_session_total(actor):
            self.fields['mode'].choices = self.fields['mode'].choices[:-1]
        if not meter_ready(policy):
            self.fields['mode'].choices = self.fields['mode'].choices[1:]
        if not policy.allow_member_internet_sessions:
            self.fields['mode'].choices = [pair for pair in self.fields['mode'].choices if pair[0] != 'membership']


def _snapshot():
    now = timezone.now()
    sessions = InternetSession.objects.select_related(
        'member', 'visit__table', 'package', 'entitlement__order', 'linked_order',
    )
    active = sessions.filter(status='active', session_type=InternetSession.SessionType.INTERNET,
                             manual_start_key__isnull=False).order_by('authorized_until', 'start_time')
    rows = [session_row(session, now) for session in active]
    review = sessions.filter(manual_start_key__isnull=False, manual_reviewed_at__isnull=True).exclude(
        status='active',
    ).order_by('ended_at')
    pending = pending_approvals_queryset(at=now).select_related(
        'visit__table', 'visit__member',
    ).order_by('fast_internet_requested_at')
    return {
        'now': now, 'rows': rows, 'pending': pending, 'review': review,
        'due_count': sum(r['overdue'] for r in rows),
        'soon_count': sum(r['soon'] for r in rows),
    }


@never_cache
@require_staff_capability('members/internet')
@require_http_methods(['GET', 'POST'])
def desk(request):
    policy = SystemSetting.objects.order_by('-updated_at', '-pk').first()
    if not policy or not policy.manual_internet_enabled:
        return redirect('staff_internet')
    if request.method == 'GET' and request.GET.get('panel') == 'active':
        return render(request, 'staff/_manual_live.html', _snapshot())
    initial = {}
    if request.method == 'GET':
        for name in ('request', 'pass'):
            number = request.GET.get(name, '')
            if not number.isascii() or not number.isdigit() or len(number) > 18:
                continue
            if name == 'request':
                credential = get_object_or_404(pending_approvals_queryset(), pk=number)
                initial.update(visit=credential.visit, credential_id=credential.pk,
                               member=credential.visit.member)
            else:
                grant = get_object_or_404(passes(), pk=number)
                initial.update(mode='pass', voucher=grant.access_code, member=grant.member,
                               guest_name=grant.guest_name)
                if grant.visit_id and grant.visit.status == 'open':
                    initial['visit'] = grant.visit
    form = StartForm(request.POST if request.method == 'POST' else None, initial=initial,
                     actor=request.user, policy=policy)
    if form.is_valid():
        try:
            session, created = start_manual_session(actor=request.user, **form.cleaned_data)
        except ValidationError as error:
            _error(form, error)
        else:
            messages.success(request, f'بدأت جلسة #{session.pk}.' if created else
                             f'الطلب مسجّل مسبقاً للجلسة #{session.pk}.')
            return redirect('staff_internet')
    grants = passes().select_related(
        'member', 'package', 'subscription', 'order',
    ).order_by('-created_at', '-pk')
    query = request.GET.get('q', '').strip()[:100]
    if query:
        grants = grants.filter(Q(access_code__iexact=query) | Q(member__name_ar__icontains=query)
                               | Q(member__phone=query) | Q(guest_name__icontains=query) | Q(guest_phone=query))
    history = InternetSession.objects.filter(manual_start_key__isnull=False).exclude(status='active').select_related(
        'member', 'package', 'linked_order', 'entitlement__order', 'visit',
    ).order_by('-ended_at', '-pk')
    return render(request, 'staff/manual_internet.html', {
        **_snapshot(), 'form': form, 'policy': policy, 'meter_ready': meter_ready(policy),
        'grants': Paginator(grants, 12).get_page(request.GET.get('page')),
        'history': Paginator(history, 15).get_page(request.GET.get('history')),
        'query': query, 'manager': is_owner_or_admin(request.user),
    })


class EndForm(forms.Form):
    total = forms.IntegerField(required=False, min_value=0, max_value=2147483647, label='المبلغ المصحّح بالليرة')
    at = forms.DateTimeField(required=False, label='وقت التوقف الفعلي عند انقطاع الخدمة',
                             widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}))
    reason = forms.CharField(required=False, max_length=250, label='سبب التصحيح')


@never_cache
@require_staff_capability('members/internet')
@require_http_methods(['GET', 'POST'])
def end_session(request, session):
    if session.status != 'active':
        return redirect('staff_internet')
    manager = can_override_session_total(request.user)
    form = EndForm(request.POST if request.method == 'POST' else None)
    if form.is_valid():
        try:
            if session.manual_start_key:
                finish_manual_session(session, actor=request.user, **form.cleaned_data)
            else:
                end_usage_session(session, actor=request.user)
        except ValidationError as error:
            _error(form, error)
        else:
            messages.success(request, 'أُوقف احتساب الوقت. تابع مع الزبون لإنهاء استخدام الشبكة.')
            return redirect('staff_internet')
    return render(request, 'staff/manual_end.html', {
        'row': session_row(session, timezone.now()), 'manager': manager,
        'form': form, 'session': session,
    })


@require_POST
@require_staff_capability('members/internet')
@transaction.atomic
def acknowledge(request, session_id):
    session = get_object_or_404(InternetSession.objects.select_for_update(),
                                pk=session_id, manual_start_key__isnull=False)
    if session.status == 'active':
        messages.error(request, 'أنه الجلسة أولاً.')
    elif not session.manual_reviewed_at:
        session.manual_reviewed_at = timezone.now()
        session.save(update_fields=['manual_reviewed_at', 'updated_at'])
        ActivityLog.objects.create(actor=request.user, action='internet.manual_followup',
                                   details={'session_id': session.pk})
        messages.success(request, 'سُجّلت متابعة الزبون. لم يتغير حسابه.')
    return redirect('staff_internet')


class PolicyForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        products = Product.objects.filter(Q(product_type=Product.ProductType.INTERNET)
                                          | Q(pk=self.instance.internet_service_product_id))
        self.fields['internet_service_product'].queryset = products.order_by('name_ar')
        self.fields['internet_service_product'].empty_label = 'إنشاء منتج خدمة خاص بالفوترة'

    class Meta:
        model = SystemSetting
        fields = (
            'manual_internet_enabled', 'allow_guest_internet_sessions', 'allow_member_internet_sessions',
            'customer_visits_enabled', 'customer_internet_self_service_enabled',
            'require_phone_for_guest_session', 'internet_metered_enabled', 'default_rate_per_hour_syp',
            'default_minimum_minutes', 'default_rounding_increment_minutes', 'default_minimum_charge_syp',
            'default_free_grace_minutes', 'default_daily_cap_syp', 'internet_service_product',
        )
        labels = {
            'default_daily_cap_syp': 'سقف مبلغ الجلسة بالليرة (اتركه فارغاً بلا سقف)',
            'customer_visits_enabled': 'جلسات الزبائن في المنيو (تشمل الطلبات والطاولات)',
            'customer_internet_self_service_enabled': 'خدمة الزبائن الذاتية (طلب فقط في النمط اليدوي)',
        }

    def clean(self):
        data = super().clean()
        if data.get('manual_internet_enabled'):
            if data.get('customer_internet_self_service_enabled') and not data.get('customer_visits_enabled'):
                self.add_error('customer_internet_self_service_enabled', 'لتلقّي الطلبات فعّل جلسات الزبائن أيضاً.')
            # Private owner/team access has no customer bill to settle. Keep
            # guarding every customer session, including unbound walk-ins.
            if not self.instance.manual_internet_enabled and InternetSession.objects.filter(
                    status='active', session_type=InternetSession.SessionType.INTERNET,
                    manual_start_key__isnull=True).exclude(
                        billing_mode=InternetSession.BillingMode.PREPAID,
                        entitlement__origin_type__in=INTERNAL_ORIGINS,
                        entitlement__access_mode=InternetPackage.AccessMode.UNLIMITED,
                        entitlement__member__isnull=True, entitlement__visit__isnull=True,
                        entitlement__order__isnull=True, entitlement__payment__isnull=True,
                        entitlement__subscription__isnull=True, member__isnull=True, visit__isnull=True,
                        linked_order__isnull=True, linked_payment__isnull=True,
                    ).exists():
                raise ValidationError('أنه جلسات الإنترنت السابقة قبل تفعيل النمط اليدوي.')
            if not (data.get('allow_guest_internet_sessions') or data.get('allow_member_internet_sessions')):
                raise ValidationError('اختر جلسات الأعضاء أو الزوار على الأقل.')
            if data.get('internet_metered_enabled') and not data.get('default_rate_per_hour_syp'):
                self.add_error('default_rate_per_hour_syp', 'حدّد سعراً موجباً أو عطّل المحاسبة حسب الوقت.')
            if data.get('default_daily_cap_syp') == 0:
                self.add_error('default_daily_cap_syp', 'اترك الحقل فارغاً أو أدخل سقفاً موجباً.')
        elif self.instance.manual_internet_enabled and InternetSession.objects.filter(
                manual_start_key__isnull=False, status='active').exists():
            raise ValidationError('أنه الجلسات اليدوية الفعّالة قبل تغيير النمط.')
        return data


@never_cache
@require_staff_capability('settings')
@transaction.atomic
def settings_page(request):
    if not is_owner_or_admin(request.user):
        raise PermissionDenied
    policy = SystemSetting.objects.select_for_update().order_by('-updated_at', '-pk').first() or SystemSetting()
    form = PolicyForm(request.POST if request.method == 'POST' else None, instance=policy)
    if form.is_valid():
        policy = form.save(commit=False)
        if policy.manual_internet_enabled and policy.internet_metered_enabled:
            policy.auto_create_order_for_metered_sessions = True
            if not policy.internet_service_product_id:
                from internet.catalog import _internet_category
                policy.internet_service_product = Product.objects.create(
                    name_ar='إنترنت حسب الوقت', category=_internet_category(), price_syp=0,
                    product_type=Product.ProductType.INTERNET, item_type=Product.ItemType.SERVICE,
                    service_type=Product.ServiceType.INTERNET, requires_preparation=False,
                    visible_on_pos=False, orderable_on_pos=False, visible_on_qr=False, orderable_on_qr=False,
                    not_discountable=True, track_margin=False,
                )
        policy.save()
        ActivityLog.objects.create(actor=request.user, action='internet.manual_policy', details={
            'enabled': policy.manual_internet_enabled, 'fields': form.changed_data,
            'rate_syp': policy.default_rate_per_hour_syp,
        })
        messages.success(request, 'حُفظت إعدادات الإنترنت. تحتفظ الجلسات القائمة بأسعارها الأصلية.')
        return redirect('staff_internet')
    return render(request, 'staff/manual_settings.html', {
        'form': form, 'packages': InternetPackage.objects.filter(visible_to_staff=True).exclude(
            access_mode=InternetPackage.AccessMode.MEMBERSHIP_CREDIT,
        ).order_by('name_ar'),
    })


class PackageForm(forms.ModelForm):
    def _update_errors(self, errors):
        # Older packages can have invalid partner or profile settings outside
        # this editor. Present those errors without exposing those fields.
        if hasattr(errors, 'error_dict'):
            for name in list(errors.error_dict):
                if name not in self.fields and name != NON_FIELD_ERRORS:
                    errors.error_dict.setdefault(NON_FIELD_ERRORS, []).extend(errors.error_dict.pop(name))
        super()._update_errors(errors)

    class Meta:
        model = InternetPackage
        fields = ('name_ar', 'price_syp', 'access_mode', 'session_minutes_limit', 'total_minutes_limit',
                  'daily_minutes_limit', 'validity_value', 'validity_unit', 'guest_allowed',
                  'member_only', 'is_active')
        labels = {
            'name_ar': 'اسم الباقة', 'price_syp': 'السعر بالليرة', 'access_mode': 'نوع الاستخدام',
            'session_minutes_limit': 'حد الجلسة بالدقائق', 'total_minutes_limit': 'رصيد الدقائق الكلي',
            'daily_minutes_limit': 'الحد اليومي بالدقائق', 'validity_value': 'مدة الصلاحية',
            'validity_unit': 'وحدة الصلاحية', 'guest_allowed': 'متاحة للزوار',
            'member_only': 'للمشتركين المؤهّلين فقط', 'is_active': 'متاحة للبيع',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['access_mode'].choices = [
            pair for pair in InternetPackage.AccessMode.choices
            if pair[0] != InternetPackage.AccessMode.MEMBERSHIP_CREDIT
        ]

    def clean(self):
        data = super().clean()
        if data.get('access_mode') == InternetPackage.AccessMode.TIMED_SESSION and not data.get('session_minutes_limit'):
            self.add_error('session_minutes_limit', 'حدّد مدة الجلسة بالدقائق.')
        for field in ('session_minutes_limit', 'total_minutes_limit', 'daily_minutes_limit', 'validity_value'):
            if data.get(field) == 0:
                self.add_error(field, 'أدخل قيمة موجبة أو اترك الحقل فارغاً.')
        return data


@never_cache
@require_staff_capability('settings')
@transaction.atomic
def package_page(request, package_id=None):
    if not is_owner_or_admin(request.user):
        raise PermissionDenied
    package = get_object_or_404(
        InternetPackage.objects.select_for_update().filter(visible_to_staff=True).exclude(
            access_mode=InternetPackage.AccessMode.MEMBERSHIP_CREDIT,
        ), pk=package_id,
    ) if package_id else InternetPackage(activation_policy=InternetPackage.ActivationPolicy.ON_FIRST_USE)
    form = PackageForm(request.POST if request.method == 'POST' else None, instance=package)
    if form.is_valid():
        package.duration_minutes = package.session_minutes_limit or 0
        package = form.save()
        ActivityLog.objects.create(actor=request.user, action='internet.manual_package', details={
            'package_id': package.pk, 'fields': form.changed_data, 'price_syp': package.price_syp,
        })
        messages.success(request, 'حُفظت الباقة. لا تتغير الأرصدة المباعة سابقاً.')
        return redirect('manual_internet_settings')
    return render(request, 'staff/manual_settings.html', {'form': form, 'package_form': True})
