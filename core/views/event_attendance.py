"""Anonymous browser-owned requests and capability-protected staff review."""
import secrets
import uuid as uuidlib

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import MaxValueValidator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accounts.permissions import require_staff_capability
from core.services.public_homepage import public_event, published_events
from core.views.public_homepage import require_public_release
from django.utils import timezone
from reservations.attendance import (
    RequestRateLimited, accepting_events, digest, normalize_phone, review_request, submit_request, withdraw_request,
)
from reservations.models import EventAttendanceRequest as AttendanceRequest
from reservations.attendance_review import attendance_review_info
from events.models import Event, EventPerformance
from member_accounts.identity import resolve_member_identity
from reservations.attendance import claim_request

from reservations.attendance_tracking import (
    OWNER_SESSION_KEY, owner_digest, owned_attendance_requests, public_attendance_item,
)


class AttendanceForm(forms.Form):
    name = forms.CharField(label='الاسم', max_length=120)
    phone = forms.RegexField(label='رقم التواصل', regex=r'^\+?[0-9٠-٩۰-۹ ()-]{5,30}$', max_length=30,
                            error_messages={'invalid': 'أدخل رقم تواصل صالحاً.'}, widget=forms.TextInput(attrs={'type': 'tel'}))
    party_size = forms.IntegerField(label='عدد الأشخاص', min_value=1)
    performance = forms.ChoiceField(label='موعد العرض', required=False, choices=())
    client_key = forms.UUIDField(widget=forms.HiddenInput)
    website = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, performances=(), **kwargs):
        super().__init__(*args, **kwargs)
        performances = tuple(performances)
        if performances:
            self.fields['performance'].choices = [
                ('', 'اختر الموعد') if len(performances) > 1 else ('', 'اختر الموعد'),
                *[(str(show.uuid), timezone.localtime(show.starts_at).strftime('%d/%m/%Y · %H:%M'))
                  for show in performances],
            ]
            self.fields['performance'].required = len(performances) > 1
        else:
            self.fields.pop('performance')
        self.fields['party_size'].max_value = settings.PUBLIC_ATTENDANCE_MAX_PARTY_SIZE
        self.fields['party_size'].validators.append(MaxValueValidator(settings.PUBLIC_ATTENDANCE_MAX_PARTY_SIZE))
        self.fields['party_size'].widget.attrs['max'] = settings.PUBLIC_ATTENDANCE_MAX_PARTY_SIZE

    def clean_phone(self):
        return normalize_phone(self.cleaned_data['phone'])


def _message(error):
    return ' '.join(error.messages)


@never_cache
@require_http_methods(['GET', 'POST'])
def attendance_form(request, uuid):
    require_public_release()
    event = get_object_or_404(published_events(), uuid=uuid)
    if request.method == 'GET' and not accepting_events().filter(pk=event.pk).exists():
        raise Http404
    performances = tuple(EventPerformance.objects.filter(
        event=event, status=EventPerformance.Status.SCHEDULED,
        starts_at__gt=timezone.now()).order_by('starts_at')[:50])
    preferred = request.GET.get('performance') or (str(performances[0].uuid) if len(performances) == 1 else '')
    form = AttendanceForm(
        request.POST if request.method == 'POST' else None,
        performances=performances,
        initial={'party_size': 1, 'client_key': uuidlib.uuid4(), 'performance': preferred},
    )
    status = 200
    if request.method == 'POST' and form.is_valid():
        if form.cleaned_data['website']:
            form.add_error(None, 'تعذر إرسال الطلب.')
            status = 400
        else:
            owner_token = request.session.get(OWNER_SESSION_KEY) or secrets.token_urlsafe(32)
            ip_hash = salted_hmac('public-attendance-ip', request.META.get('REMOTE_ADDR', 'unknown'), algorithm='sha256').hexdigest()
            try:
                row = submit_request(
                    event_uuid=event.uuid, owner_hash=digest(owner_token), ip_hash=ip_hash,
                    performance_uuid=form.cleaned_data.get('performance') or None,
                    **{key: form.cleaned_data[key] for key in ['client_key', 'name', 'phone', 'party_size']},
                )
            except RequestRateLimited:
                form.add_error(None, 'وصلت للحد المؤقت للطلبات. حاول لاحقاً.')
                status = 429
            except ValidationError as error:
                form.add_error(None, _message(error))
                status = 409
            else:
                if not request.session.get(OWNER_SESSION_KEY):
                    request.session[OWNER_SESSION_KEY] = owner_token
                return redirect('public_attendance_receipt', uuid=row.uuid)
    elif request.method == 'POST':
        status = 400
    return render(request, 'public/attendance_form.html', {'event': public_event(event, now=timezone.now()), 'form': form,
        'response_window': settings.PUBLIC_ATTENDANCE_RESPONSE}, status=status)


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
def attendance_receipt(request, uuid):
    require_public_release()
    owner = owner_digest(request)
    identity = resolve_member_identity(request, touch=False)
    account_id = identity.account.pk if identity else None
    row = get_object_or_404(owned_attendance_requests(owner, account_id), uuid=uuid)
    error = ''
    if request.method == 'POST':
        action = request.POST.get('action')
        if action not in {'withdraw', 'claim'}:
            raise Http404
        try:
            if action == 'claim':
                if not identity or not owner or row.owner_hash != owner:
                    raise Http404
                claim_request(row.uuid, owner_hash=owner, account_id=account_id)
            else:
                withdraw_request(row.uuid, owner_hash=owner, account_id=account_id)
        except AttendanceRequest.DoesNotExist:
            raise Http404
        except ValidationError as exc:
            error = _message(exc)
            row = get_object_or_404(owned_attendance_requests(owner, account_id), uuid=uuid)
        else:
            return redirect('public_attendance_receipt', uuid=row.uuid)
    receipt = public_attendance_item(row)
    response = render(request, 'public/attendance_receipt.html', {
        'receipt': receipt, 'response_window': settings.PUBLIC_ATTENDANCE_RESPONSE, 'error': error, 'account_linked': bool(row.account_id),
        'can_claim': bool(identity and owner and not row.account_id and row.owner_hash == owner),
        'claim_login': not identity and not row.account_id,
    }, status=409 if error else 200)
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


@never_cache
@require_http_methods(['GET', 'HEAD'])
def attendance_history(request):
    require_public_release()
    owner = owner_digest(request)
    rows = owned_attendance_requests(owner) if owner else AttendanceRequest.objects.none()
    page = Paginator(rows, 12).get_page(request.GET.get('page'))
    items = tuple(public_attendance_item(row) for row in page.object_list)
    response = render(request, 'public/attendance_history.html', {'items': items, 'page': page})
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


@never_cache
@require_http_methods(['GET', 'HEAD'])
def member_attendance_history(request):
    require_public_release()
    identity = resolve_member_identity(request, touch=False)
    if identity is None:
        return redirect(reverse('member_account_login') + '?next=' + reverse('member_attendance_history'))
    page = Paginator(owned_attendance_requests(account_id=identity.account.pk), 12).get_page(request.GET.get('page'))
    response = render(request, 'public/attendance_history.html', {
        'items': tuple(public_attendance_item(row) for row in page.object_list),
        'page': page, 'account_history': True,
    })
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


class AttendanceQueueFilterForm(forms.Form):
    status = forms.ChoiceField(label='الحالة', choices=[('all', 'الكل'), *AttendanceRequest.Status.choices])
    event = forms.UUIDField(label='الفعالية', required=False, widget=forms.Select)
    q = forms.CharField(label='الاسم أو رقم التواصل أو عنوان الفعالية', required=False, max_length=80,
                        widget=forms.TextInput(attrs={'type': 'search', 'autocomplete': 'off'}))

    def __init__(self, *args, event_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['event'].widget.choices = [('', 'كل الفعاليات'), *event_choices]


@require_staff_capability('reservations')
@never_cache
@require_http_methods(['GET'])
def staff_attendance_requests(request):
    values = request.GET.copy()
    values.setdefault('status', 'pending')
    # Bound the chooser to recent source events; filtered URLs also support
    # older/deleted event snapshots without exposing any public contact lookup.
    recent = Event.objects.filter(attendance_requests__isnull=False).distinct().order_by('-starts_at', '-pk')[:100]
    choices = [(str(event.uuid), f'{event.title_ar} · {timezone.localtime(event.starts_at):%d/%m/%Y}') for event in recent]
    raw_event = values.get('event', '')
    try:
        selected = uuidlib.UUID(raw_event) if raw_event else None
    except (ValueError, AttributeError):
        selected = None
    if selected:
        values['event'] = str(selected)
    if selected and str(selected) not in {key for key, _ in choices}:
        snapshot = AttendanceRequest.objects.filter(event_uuid=selected).order_by('-created_at', '-pk').first()
        choices.append((str(selected), snapshot.event_title if snapshot else 'الفعالية المحددة'))
    form = AttendanceQueueFilterForm(values, event_choices=choices)
    rows = AttendanceRequest.objects.select_related('event', 'reservation').order_by('-created_at', '-pk')
    valid = form.is_valid()
    if valid:
        state, event_uuid, query = (form.cleaned_data[key] for key in ['status', 'event', 'q'])
        if state != 'all':
            rows = rows.filter(status=state)
        if event_uuid:
            rows = rows.filter(event_uuid=event_uuid)
        if query:
            condition = Q(name__icontains=query) | Q(event_title__icontains=query) | Q(event__title_ar__icontains=query)
            phone = query.translate(str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789'))
            phone = ''.join(char for char in phone if char not in ' ()-')
            if phone:
                condition |= Q(phone__icontains=phone)
            rows = rows.filter(condition)
    else:
        rows = rows.none()
    query_values = values.copy()
    query_values.pop('page', None)
    return render(request, 'staff/attendance_requests.html', {
        'page': Paginator(rows, 25).get_page(request.GET.get('page')), 'filter_form': form,
        'filter_query': query_values.urlencode(),
    }, status=200 if valid else 400)


@require_staff_capability('reservations')
@never_cache
@require_http_methods(['GET', 'POST'])
def staff_attendance_request(request, uuid):
    row = get_object_or_404(AttendanceRequest.objects.select_related('event', 'reservation', 'reviewed_by'), uuid=uuid)
    if request.method == 'POST':
        try:
            review_request(row.uuid, actor=request.user, action=request.POST.get('action'), reason=request.POST.get('reason', ''))
        except ValidationError as error:
            messages.error(request, _message(error))
        else:
            messages.success(request, 'تمت معالجة طلب الحضور.')
        return redirect('staff_attendance_request', uuid=row.uuid)
    return render(request, 'staff/attendance_request.html', {'attendance': row, 'review_info': attendance_review_info(row)})
