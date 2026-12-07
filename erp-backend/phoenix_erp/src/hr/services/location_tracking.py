"""
Office-hours location log: while a staff member has Phoenix open during
office hours (settings.OFFICE_HOURS_START–END, attendance time zone), the
web app sends their location every few minutes. Each reading is stored
with its distance from the acting branch's office point and whether that
is inside the clock-in radius (same rule as clock-in, GPS allowance
included).
"""
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.conf import settings

from hr.models import StaffLocationPing
from hr.services.attendance_clock import attendance_now
from hr.utils import validate_attendance_location

# Readings closer together than this are dropped (several open tabs, focus events).
MIN_PING_GAP = timedelta(seconds=120)


def _parse_hhmm(value, default):
    try:
        h, m = str(value).split(':')[:2]
        return time(int(h), int(m))
    except (TypeError, ValueError):
        return default


def office_hours():
    start = _parse_hhmm(getattr(settings, 'OFFICE_HOURS_START', None), time(8, 30))
    end = _parse_hhmm(getattr(settings, 'OFFICE_HOURS_END', None), time(17, 30))
    return start, end


def office_hours_info(now=None):
    now = now or attendance_now()
    start, end = office_hours()
    return {
        'start': start.strftime('%H:%M'),
        'end': end.strftime('%H:%M'),
        'now_within': start <= now.time() < end,
    }


def record_ping(*, staff, branch, latitude, longitude, accuracy=None, now=None):
    """
    Store one reading. Returns (ping or None, reason) — reason is 'recorded',
    'outside_office_hours', 'too_soon' or 'invalid'.
    """
    now = now or attendance_now()
    if not office_hours_info(now)['now_within']:
        return None, 'outside_office_hours'
    try:
        lat = Decimal(str(latitude)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
        lng = Decimal(str(longitude)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return None, 'invalid'
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None, 'invalid'
    try:
        acc = float(accuracy) if accuracy is not None else None
    except (TypeError, ValueError):
        acc = None
    if acc is not None and acc < 0:
        acc = None

    last = StaffLocationPing.objects.filter(staff=staff).order_by('-recorded_at').first()
    if last is not None and now - last.recorded_at < MIN_PING_GAP:
        return None, 'too_soon'

    distance_m = in_office = None
    if branch is not None and branch.latitude is not None and branch.longitude is not None:
        ok, distance_km, _ = validate_attendance_location(branch, lat, lng, accuracy_m=acc)
        distance_m = round(distance_km * 1000)
        in_office = ok

    ping = StaffLocationPing.objects.create(
        staff=staff, branch=branch, recorded_at=now, date=now.date(),
        latitude=lat, longitude=lng,
        accuracy_meters=round(acc) if acc is not None else None,
        distance_meters=distance_m, in_office=in_office,
    )
    return ping, 'recorded'
