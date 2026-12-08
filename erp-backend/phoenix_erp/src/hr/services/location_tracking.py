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

from hr.models import StaffLocationPing, StaffTrackingEvent
from hr.services.attendance_clock import attendance_now
from hr.utils import validate_attendance_location

# Readings closer together than this are dropped (several open tabs, focus events).
MIN_PING_GAP = timedelta(seconds=120)
# Readings taken offline are accepted for this long after they were taken.
MAX_LATE_UPLOAD = timedelta(hours=12)
# The same event repeated within this window is stored once.
MIN_EVENT_GAP = timedelta(seconds=60)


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


def _reading_time(taken_at, now):
    """
    When a reading was taken: `now`, or the device's time for a reading
    taken offline and uploaded later (ISO string). Returns (when, late).
    """
    if not taken_at:
        return now, False
    from django.utils.dateparse import parse_datetime
    try:
        when = parse_datetime(str(taken_at))
    except (TypeError, ValueError):
        when = None
    if when is None or when.tzinfo is None:
        return now, False
    when = when.astimezone(now.tzinfo).replace(microsecond=0)
    if when > now + timedelta(minutes=1) or now - when > MAX_LATE_UPLOAD:
        return None, False
    if now - when < timedelta(minutes=2):
        return now, False
    return when, True


def record_event(*, staff, branch, event, now=None):
    """Store one tracking event (office hours only). Returns (event or None, reason)."""
    now = now or attendance_now()
    if event not in dict(StaffTrackingEvent.EVENT_CHOICES):
        return None, 'invalid'
    if not office_hours_info(now)['now_within']:
        return None, 'outside_office_hours'
    last = StaffTrackingEvent.objects.filter(staff=staff).order_by('-recorded_at').first()
    if last is not None and last.event == event and now - last.recorded_at < MIN_EVENT_GAP:
        return None, 'duplicate'
    return StaffTrackingEvent.objects.create(
        staff=staff, branch=branch, event=event, recorded_at=now, date=now.date(),
    ), 'recorded'


def record_ping(*, staff, branch, latitude, longitude, accuracy=None, taken_at=None, now=None):
    """
    Store one reading. Returns (ping or None, reason) — reason is 'recorded',
    'outside_office_hours', 'too_soon' or 'invalid'. `taken_at` (ISO time)
    is for a reading taken while offline and uploaded later.
    """
    now = now or attendance_now()
    when, late = _reading_time(taken_at, now)
    if when is None:
        return None, 'invalid'
    if not office_hours_info(when)['now_within']:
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

    if StaffLocationPing.objects.filter(
        staff=staff,
        recorded_at__gt=when - MIN_PING_GAP,
        recorded_at__lt=when + MIN_PING_GAP,
    ).exists():
        return None, 'too_soon'

    distance_m = in_office = None
    if branch is not None and branch.latitude is not None and branch.longitude is not None:
        ok, distance_km, _ = validate_attendance_location(branch, lat, lng, accuracy_m=acc)
        distance_m = round(distance_km * 1000)
        in_office = ok

    ping = StaffLocationPing.objects.create(
        staff=staff, branch=branch, recorded_at=when, date=when.date(),
        latitude=lat, longitude=lng,
        accuracy_meters=round(acc) if acc is not None else None,
        distance_meters=distance_m, in_office=in_office, sent_late=late,
    )
    return ping, 'recorded'


# A stretch longer than this with no reading during office hours is a gap.
GAP_THRESHOLD = timedelta(minutes=10)

# Events that explain why readings stopped, and what to call the gap.
STOP_REASONS = {
    StaffTrackingEvent.CLOSED: 'Closed Phoenix',
    StaffTrackingEvent.LOGGED_OUT: 'Logged out',
    StaffTrackingEvent.LOCATION_BLOCKED: 'Blocked location access',
    StaffTrackingEvent.LOCATION_UNAVAILABLE: 'Location unavailable (GPS off / no fix)',
    StaffTrackingEvent.BACKGROUNDED: 'Phoenix in the background / screen locked',
}
# Closing, logging out or blocking location is something the person did.
INTENTIONAL = {
    StaffTrackingEvent.CLOSED, StaffTrackingEvent.LOGGED_OUT, StaffTrackingEvent.LOCATION_BLOCKED,
}


def gaps(readings, events, horizon, fmt):
    """
    Stretches with no location reading longer than GAP_THRESHOLD, from the
    first reading of the day up to `horizon` (now, or the end of office
    hours), each labelled with the last stop event inside it. No such event
    means the signal was simply lost (offline, phone off or app killed).
    """
    if not readings:
        return []
    times = [r.recorded_at for r in readings]
    spans = list(zip(times, times[1:]))
    if horizon - times[-1] > GAP_THRESHOLD:
        spans.append((times[-1], horizon))
    out = []
    for start, end in spans:
        if end - start <= GAP_THRESHOLD:
            continue
        stops = [e for e in events if start <= e.recorded_at < end and e.event in STOP_REASONS]
        # Prefer an intentional act over "backgrounded" when both happened.
        reason = None
        for e in reversed(stops):
            if e.event in INTENTIONAL:
                reason = e
                break
        if reason is None and stops:
            reason = stops[-1]
        out.append({
            'from': fmt(start),
            'to': fmt(end),
            'minutes': int((end - start).total_seconds() // 60),
            'ongoing': end == horizon,
            'reason': reason.event if reason else 'no_signal',
            'label': (
                f'{STOP_REASONS[reason.event]} at {fmt(reason.recorded_at)}' if reason
                else 'No signal: offline, phone off or Phoenix killed'
            ),
            'intentional': bool(reason and reason.event in INTENTIONAL),
        })
    return out
