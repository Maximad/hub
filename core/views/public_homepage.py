"""Anonymous discovery only. All transactional entry points remain unchanged."""
from django.conf import settings
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from core.services.public_homepage import (
    current_events, public_event, public_homepage_context, published_events,
)
from core.views import menu
from core.services.public_discovery import public_discovery_navigation


def require_public_release():
    if not settings.PUBLIC_HOMEPAGE_ENABLED:
        raise Http404


@never_cache
@require_safe
def homepage(request):
    if not settings.PUBLIC_HOMEPAGE_ENABLED:
        return menu.dashboard(request)
    from core.services.guest_journey import issue
    context = public_homepage_context()
    context['journey'] = issue(request, 'calendar' if context['events'] else 'empty')
    return render(request, 'public/homepage.html', context)


@never_cache
@require_safe
def event_list(request):
    require_public_release()
    now = timezone.now()
    page = Paginator(current_events(now), 12).get_page(request.GET.get('page'))
    events = tuple(public_event(event, now=now) for event in page.object_list)
    return render(request, 'public/events.html', {'events': events, 'page': page, 'public_homepage_live': True, **public_discovery_navigation(now=now)})


@never_cache
@require_safe
def event_detail(request, uuid):
    require_public_release()
    event = get_object_or_404(published_events(), uuid=uuid)
    from reservations.attendance import accepting_events
    now = timezone.now()
    return render(request, 'public/event_detail.html', {
        'public_homepage_live': True, **public_discovery_navigation(now=now),
        'attendance_request_url': reverse('public_attendance_form', kwargs={'uuid': event.uuid}) if accepting_events().filter(pk=event.pk).exists() else '',
        'event': public_event(event, now=now),
    })
