"""Opt-in first-party measurements. Commerce must succeed if measurement fails."""
from datetime import timedelta
import uuid

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.http import HttpResponse
from django.views.decorators.http import require_POST

from core.models import GuestJourney, Order
from operations.dates import current_business_date


def _enabled(request):
    return (settings.PUBLIC_JOURNEY_METRICS and not request.user.is_authenticated
            and request.headers.get('DNT') != '1' and request.headers.get('Sec-GPC') != '1')


def _read(request):
    if not _enabled(request):
        return None
    try:
        return signing.loads(request.POST.get('journey', ''), salt='hub.guest', max_age=4 * 3600)
    except signing.BadSignature:
        return None


def issue(request, channel):
    if not _enabled(request):
        return ''
    previous = _read(request)
    if previous and previous[1] == channel:
        return request.POST['journey']
    token = uuid.uuid4().hex
    if channel in ('calendar', 'empty'):
        key = f'{current_business_date()}-{channel}'
        saved = request.session.get('hub_home_view', {})
        if saved.get('key') == key:
            token = saved['token']
        else:
            request.session['hub_home_view'] = {'key': key, 'token': token}
    return signing.dumps([token, channel], salt='hub.guest')


def _record(token, channel, *, intent=False, takeaway=False, order_id=None):
    row, _ = GuestJourney.objects.get_or_create(token=token, defaults={
        'business_date': current_business_date(), 'channel': channel,
        'takeaway': takeaway, 'visit_intent': intent,
    })
    if intent and not row.visit_intent:
        GuestJourney.objects.filter(pk=token).update(visit_intent=True)
    if channel in ('qr', 'menu') and row.takeaway != takeaway and not order_id:
        GuestJourney.objects.filter(pk=token, order__isnull=True).update(takeaway=takeaway)
    if order_id:
        GuestJourney.objects.filter(pk=token, order__isnull=True).update(order_id=order_id, takeaway=takeaway)


@require_POST
def observe(request):
    data = _read(request)
    if not data:
        return HttpResponse(status=204)
    token, channel = data
    action = request.POST.get('step')
    if channel in ('calendar', 'empty') and action in ('home', 'intent'):
        _record(token, channel, intent=action == 'intent')
    elif channel in ('menu', 'qr') and action == 'cart':
        _record(token, channel, takeaway=request.POST.get('mode') == Order.FulfillmentMode.TAKEAWAY)
    return HttpResponse(status=204)


def track_order(request, order, table):
    data = _read(request)
    if data and data[1] == ('qr' if table else 'menu'):
        takeaway = order.fulfillment_mode == Order.FulfillmentMode.TAKEAWAY
        transaction.on_commit(
            lambda: _record(*data, order_id=order.pk, takeaway=takeaway), robust=True,
        )


def prune():
    return GuestJourney.objects.filter(business_date__lt=current_business_date() - timedelta(days=34)).delete()[0]
