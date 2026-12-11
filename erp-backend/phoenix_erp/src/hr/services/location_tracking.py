"""
Office-hours location log: while a staff member has Phoenix open during
office hours (settings.OFFICE_HOURS_START–END, attendance time zone), the
web app sends their location every few minutes. Each reading is stored
with its distance from the acting branch's office point and whether it is
inside the configured office radius. Readings outside that radius but within
the phone's GPS uncertainty are marked unclear rather than in-office.
"""
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.conf import settings

from hr.models import StaffLocationPing, StaffTrackingEvent
from hr.services.attendance_clock import attendance_now, attendance_tz
from hr.utils import classify_office_location, validate_attendance_location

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


def record_event(*, staff, branch, event, detail='', now=None):
    """
    Store one tracking event (office hours only). Returns (event or None,
    reason). `detail` is what the phone reported (location events).
    """
    now = now or attendance_now()
    if event not in dict(StaffTrackingEvent.EVENT_CHOICES):
        return None, 'invalid'
    if not office_hours_info(now)['now_within']:
        return None, 'outside_office_hours'
    detail = str(detail or '').strip()[:255]
    last = StaffTrackingEvent.objects.filter(staff=staff).order_by('-recorded_at', '-pk').first()
    if (
        last is not None and last.event == event and last.detail == detail
        and now - last.recorded_at < MIN_EVENT_GAP
    ):
        return None, 'duplicate'
    return StaffTrackingEvent.objects.create(
        staff=staff, branch=branch, event=event, detail=detail, recorded_at=now, date=now.date(),
    ), 'recorded'


def clocked_in_at(staff, when):
    """True if `staff` was clocked in (and not yet out) at `when` (local time)."""
    from hr.models import Attendance
    local = when.astimezone(attendance_tz())
    att = Attendance.objects.filter(staff=staff, date=local.date()).first()
    return bool(
        att and att.clock_in and att.clock_in <= local.time()
        and (att.clock_out is None or local.time() <= att.clock_out)
    )


def record_ping(*, staff, branch, latitude, longitude, accuracy=None, taken_at=None, now=None):
    """
    Store one reading. Returns (ping or None, reason) — reason is 'recorded',
    'outside_office_hours', 'too_soon' or 'invalid'. `taken_at` (ISO time)
    is for a reading taken while offline and uploaded later.

    Readings are kept during office hours, and outside them only while the
    person is clocked in (they've said they're at work), so a late stay
    shows up and a forgotten clock-out can be proposed at the right time.
    """
    now = now or attendance_now()
    when, late = _reading_time(taken_at, now)
    if when is None:
        return None, 'invalid'
    if not office_hours_info(when)['now_within'] and not clocked_in_at(staff, when):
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
        # The map's "in office" status uses the configured boundary exactly.
        # Clock-in validation separately adds GPS uncertainty so a poor fix
        # does not block staff who are actually inside the building.
        _, distance_km, _ = validate_attendance_location(branch, lat, lng)
        distance_m = round(distance_km * 1000)
        in_office = classify_office_location(
            distance_km * 1000, acc, getattr(branch, 'attendance_radius_meters', None)
        )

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
    moment Phoenix was first open that day (first reading or first app
    event, whichever is earlier) up to `horizon` (now, the end of office
    hours, or clock-out), each labelled with the last stop event inside it.
    So a morning with location blocked from the start is a gap too. No such
    event means the signal was simply lost (offline, phone off or app killed).
    """
    times = [r.recorded_at for r in readings]
    first_event = min((e.recorded_at for e in events), default=None)
    spans = []
    if first_event is not None and (not times or first_event < times[0]):
        # Phoenix was open before the first reading (or never got one).
        spans.append((first_event, times[0] if times else horizon))
    spans += list(zip(times, times[1:]))
    if times and horizon - times[-1] > GAP_THRESHOLD:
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


# ---------------------------------------------------------------------------
# Retention: keep detail for LOCATION_LOG_RETENTION_DAYS, then one summary
# row per staff member per day.
# ---------------------------------------------------------------------------

def retention_days():
    return max(1, int(getattr(settings, 'LOCATION_LOG_RETENTION_DAYS', 183) or 183))


def retention_cutoff(today=None):
    """Days before this date have been (or are due to be) condensed into summaries."""
    today = today or attendance_now().date()
    return today - timedelta(days=retention_days())


def summarise_day(staff_id, day, readings, events, clock_out=None):
    """
    Condense one staff member's day. `readings` / `events` are that day's
    StaffLocationPing / StaffTrackingEvent rows in time order; `clock_out`
    (a time) ends the day early, like the live view.
    """
    from collections import Counter
    from hr.services.attendance_clock import attendance_tz

    tz = attendance_tz()
    _, end = office_hours()
    horizon = datetime.combine(day, end, tzinfo=tz)
    if clock_out is not None:
        horizon = min(horizon, datetime.combine(day, clock_out, tzinfo=tz))

    in_min = away_min = 0.0
    for cur, nxt in zip(readings, readings[1:]):
        span = nxt.recorded_at - cur.recorded_at
        if span > GAP_THRESHOLD:
            continue  # counted as a gap
        minutes = span.total_seconds() / 60
        if cur.in_office:
            in_min += minutes
        elif cur.in_office is False:
            away_min += minutes

    day_gaps = gaps(readings, events, horizon, lambda dt: dt.astimezone(tz).strftime('%H:%M'))
    branch_counts = Counter(r.branch_id for r in readings if r.branch_id)
    local = lambda dt: dt.astimezone(tz).time().replace(second=0, microsecond=0)  # noqa: E731
    return dict(
        staff_id=staff_id,
        date=day,
        branch_id=branch_counts.most_common(1)[0][0] if branch_counts else None,
        first_seen=local(readings[0].recorded_at) if readings else None,
        last_seen=local(readings[-1].recorded_at) if readings else None,
        readings_count=len(readings),
        in_office_count=sum(1 for r in readings if r.in_office),
        away_count=sum(1 for r in readings if r.in_office is False),
        offline_count=sum(1 for r in readings if r.sent_late),
        in_office_minutes=round(in_min),
        away_minutes=round(away_min),
        gaps_count=len(day_gaps),
        gap_minutes=sum(g['minutes'] for g in day_gaps),
        intentional_gaps_count=sum(1 for g in day_gaps if g['intentional']),
        events_count=len(events),
    )


def purge_old_location_log(*, today=None, dry_run=False):
    """
    For every day older than the retention period: write one summary per
    staff member (if not already there), then delete that day's readings and
    app events. Works a day at a time. Returns counts.
    """
    from django.db import transaction
    from hr.models import Attendance, StaffLocationDaySummary

    cutoff = retention_cutoff(today)
    days = sorted(
        set(StaffLocationPing.objects.filter(date__lt=cutoff).values_list('date', flat=True).distinct())
        | set(StaffTrackingEvent.objects.filter(date__lt=cutoff).values_list('date', flat=True).distinct())
    )
    stats = {'cutoff': cutoff.isoformat(), 'days': len(days), 'summaries': 0, 'readings': 0, 'events': 0}
    for day in days:
        readings_qs = StaffLocationPing.objects.filter(date=day).order_by('recorded_at')
        events_qs = StaffTrackingEvent.objects.filter(date=day).order_by('recorded_at')
        by_staff_r, by_staff_e = {}, {}
        for r in readings_qs:
            by_staff_r.setdefault(r.staff_id, []).append(r)
        for e in events_qs:
            by_staff_e.setdefault(e.staff_id, []).append(e)
        staff_ids = set(by_staff_r) | set(by_staff_e)
        clock_outs = dict(
            Attendance.objects.filter(date=day, staff_id__in=staff_ids, clock_out__isnull=False)
            .values_list('staff_id', 'clock_out')
        )
        done = set(
            StaffLocationDaySummary.objects.filter(date=day, staff_id__in=staff_ids)
            .values_list('staff_id', flat=True)
        )
        new = []
        for sid in staff_ids - done:
            data = summarise_day(sid, day, by_staff_r.get(sid, []), by_staff_e.get(sid, []), clock_outs.get(sid))
            new.append(StaffLocationDaySummary(**data))
        stats['summaries'] += len(new)
        stats['readings'] += len(readings_qs)
        stats['events'] += len(events_qs)
        if dry_run:
            continue
        with transaction.atomic():
            StaffLocationDaySummary.objects.bulk_create(new, ignore_conflicts=True)
            StaffLocationPing.objects.filter(date=day).delete()
            StaffTrackingEvent.objects.filter(date=day).delete()
    return stats
