"""Business dates for sales, independent of network and day-opening workflows."""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone


def current_business_date(at=None):
    at = timezone.localtime(at or timezone.now())
    cutoff_hour = int(getattr(settings, 'BUSINESS_DAY_CUTOFF_HOUR', 4))
    if at.hour < cutoff_hour:
        return (at - timedelta(days=1)).date()
    return at.date()
