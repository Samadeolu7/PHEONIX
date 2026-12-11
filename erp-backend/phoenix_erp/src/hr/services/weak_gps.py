"""
Weak-GPS clock-in proposals.

Some phones can't get a precise enough fix to pass the clock-in check even
when the person is at their desk. The office radius stays as it is; instead,
the office-hours readings Phoenix already takes every few minutes are
looked at together. When they add up to being at work for at least
WEAK_GPS_MIN_MINUTES (readings near the office, with no clearly-away
reading in between), a clock-in at the first of those
readings is *proposed* for review. Nothing is changed until a reviewer
approves it (the end-of-day review); then the person is clocked in at that
time, or an existing later clock-in is moved earlier.

Clock-outs: the next morning, anyone still clocked in from the day before
(weak GPS stopped the clock-out, or they forgot) gets a proposed clock-out
at their last reading near the office after clocking in. Readings carry on
after office hours while someone is clocked in, so a late stay counts.

Only GPS counts. The office's internet address can't be used as evidence:
a MiFi / mobile-data connection's address is shared with the network's
other customers and changes.
"""
import logging
from datetime import datetime, timedelta
from statistics import median

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from hr.models import Attendance, Staff, StaffLocationPing, WeakGpsClockIn
from hr.services.attendance_clock import attendance_now, attendance_tz, refresh_hours

logger = logging.getLogger(__name__)

# Readings more than this far apart end a run (the app reads every ~3 min).
RUN_BREAK = timedelta(minutes=15)
MIN_READINGS = 5
# A weak reading counts if the office is inside its uncertainty circle, up
# to this much uncertainty (beyond it, a reading says nothing useful).
MAX_USEFUL_ACCURACY_M = 1000
# The run's typical (median) position must be at most this far outside the radius.
CENTRE_MARGIN_M = 300


def min_minutes():
    return int(getattr(settings, 'WEAK_GPS_MIN_MINUTES', 60) or 60)


def _radius(ping):
    return getattr(ping.branch, 'attendance_radius_meters', None) or 50


def reading_kind(ping):
    """
    'in' (inside the radius), 'weak' (outside, but the office is within its
    stated accuracy), or None (away, or too vague to say anything).
    """
    d, acc = ping.distance_meters, ping.accuracy_meters
    if d is None:
        return None
    radius = _radius(ping)
    if d <= radius:
        return 'in'
    if acc and d <= radius + min(acc, MAX_USEFUL_ACCURACY_M):
        return 'weak'
    return None


def find_presence(readings):
    """
    The first run of readings that adds up to being at work, as a dict, or
    None. `readings` are one person's pings for a day, oldest first.
    """
    need = timedelta(minutes=min_minutes())

    def check(run):
        if len(run) < MIN_READINGS or run[-1][0].recorded_at - run[0][0].recorded_at < need:
            return None
        med = median(p.distance_meters for p, _ in run)
        if med > _radius(run[0][0]) + CENTRE_MARGIN_M:
            return None
        accs = [p.accuracy_meters for p, _ in run if p.accuracy_meters is not None]
        return {
            'first': run[0][0].recorded_at,
            'last': run[-1][0].recorded_at,
            'minutes': int((run[-1][0].recorded_at - run[0][0].recorded_at).total_seconds() // 60),
            'readings': len(run),
            'median_distance': round(med),
            'median_accuracy': round(median(accs)) if accs else None,
            'branch': run[0][0].branch,
        }

    run = []
    for p in readings:
        kind = reading_kind(p)
        if kind is None or (run and p.recorded_at - run[-1][0].recorded_at > RUN_BREAK):
            found = check(run)
            if found:
                return found
            run = []
        if kind is not None:
            run.append((p, kind))
    return check(run)


def propose_for(staff, day):
    """
    Create or refresh the pending proposal for `staff` on `day` from their
    readings. Returns it, or None when there's nothing to propose (not
    enough evidence, or they already clocked in at or before that time).
    Reviewed proposals are never changed.
    """
    existing = WeakGpsClockIn.objects.filter(staff=staff, date=day, kind=WeakGpsClockIn.CLOCK_IN).first()
    if existing is not None and existing.status != WeakGpsClockIn.PENDING:
        return existing
    readings = list(
        StaffLocationPing.objects.filter(staff=staff, date=day)
        .select_related('branch').order_by('recorded_at')
    )
    found = find_presence(readings)
    if found is None:
        return existing
    tz = attendance_tz()
    proposed = found['first'].astimezone(tz).time().replace(second=0, microsecond=0)
    att = Attendance.objects.filter(staff=staff, date=day).first()
    if att is not None and att.clock_in is not None and att.clock_in <= proposed:
        # Clocked in normally at or before then: nothing to propose.
        if existing is not None:
            existing.delete()
        return None
    fields = {
        'branch': found['branch'],
        'proposed_time': proposed,
        'first_reading_at': found['first'],
        'last_reading_at': found['last'],
        'minutes': found['minutes'],
        'readings_count': found['readings'],
        'median_distance_meters': found['median_distance'],
        'median_accuracy_meters': found['median_accuracy'],
    }
    if existing is not None:
        for k, v in fields.items():
            setattr(existing, k, v)
        existing.save()
        return existing
    try:
        return WeakGpsClockIn.objects.create(staff=staff, date=day, kind=WeakGpsClockIn.CLOCK_IN, **fields)
    except IntegrityError:
        return WeakGpsClockIn.objects.filter(staff=staff, date=day, kind=WeakGpsClockIn.CLOCK_IN).first()


def day_over(day):
    """True once `day` has ended: only then can nobody still be working late."""
    return attendance_now().date() > day


def propose_clock_out(staff, day):
    """
    For someone still clocked in when the day is over: propose clocking
    them out at their last reading near the office after they clocked in.
    Returns the proposal, or None (not clocked in / already out / no
    reading near the office after clocking in / day not over yet).
    """
    kind = WeakGpsClockIn.CLOCK_OUT
    existing = WeakGpsClockIn.objects.filter(staff=staff, date=day, kind=kind).first()
    if existing is not None and existing.status != WeakGpsClockIn.PENDING:
        return existing
    att = Attendance.objects.filter(staff=staff, date=day).first()
    if att is None or att.clock_in is None or att.clock_out is not None or not day_over(day):
        if existing is not None and att is not None and att.clock_out is not None:
            existing.delete()  # they clocked out themselves
            return None
        return existing
    tz = attendance_tz()
    since = datetime.combine(day, att.clock_in, tzinfo=tz)
    readings = list(
        StaffLocationPing.objects.filter(staff=staff, date=day, recorded_at__gte=since)
        .select_related('branch').order_by('recorded_at')
    )
    near = [p for p in readings if reading_kind(p) is not None]
    if not near:
        return existing
    last = near[-1]
    seen_away = next((p.recorded_at for p in readings if p.recorded_at > last.recorded_at), None)
    accs = [p.accuracy_meters for p in near if p.accuracy_meters is not None]
    fields = {
        'branch': att.branch or last.branch,
        'proposed_time': last.recorded_at.astimezone(tz).time().replace(second=0, microsecond=0),
        'first_reading_at': near[0].recorded_at,
        'last_reading_at': last.recorded_at,
        'minutes': int((last.recorded_at - near[0].recorded_at).total_seconds() // 60),
        'readings_count': len(near),
        'median_distance_meters': round(median(p.distance_meters for p in near)),
        'median_accuracy_meters': round(median(accs)) if accs else None,
        'seen_away_at': seen_away,
    }
    if existing is not None:
        for k, v in fields.items():
            setattr(existing, k, v)
        existing.save()
        return existing
    try:
        return WeakGpsClockIn.objects.create(staff=staff, date=day, kind=kind, **fields)
    except IntegrityError:
        return WeakGpsClockIn.objects.filter(staff=staff, date=day, kind=kind).first()


class ReviewError(Exception):
    pass


def approve(proposal, *, actor, note=''):
    """
    clock_in: clock them in at the proposed time (or move a later clock-in
    earlier). clock_out: clock them out at the proposed time.
    """
    if proposal.status != WeakGpsClockIn.PENDING:
        raise ReviewError('This has already been reviewed.')
    if proposal.kind == WeakGpsClockIn.CLOCK_OUT:
        return _approve_clock_out(proposal, actor=actor, note=note)
    reviewer = (actor.get_full_name() or actor.username) if actor else 'a reviewer'
    line = (
        f'Clock-in set to {proposal.proposed_time:%H:%M} from {proposal.minutes} min of '
        f'office readings (weak GPS), approved by {reviewer}.'
    )
    with transaction.atomic():
        record = (
            Attendance.all_objects.select_for_update()
            .filter(staff=proposal.staff, date=proposal.date).first()
        )
        if record is None:
            record = Attendance(
                tenant=proposal.staff.tenant, staff=proposal.staff, date=proposal.date,
                owner=actor, created_by=actor, status='present',
                branch=proposal.branch or proposal.staff.branch,
            )
        elif record.is_deleted:
            record.is_deleted = False
            record.clock_out = None
            record.leave_request = None
            record.notes = ''
        if record.clock_in is None or record.clock_in > proposal.proposed_time:
            record.clock_in = proposal.proposed_time
        record.status = 'present'
        if not record.branch_id:
            record.branch = proposal.branch or proposal.staff.branch
        record.notes = f'{record.notes}\n{line}'.strip() if record.notes else line
        refresh_hours(record)
        record.save()
        proposal.status = WeakGpsClockIn.APPROVED
        proposal.reviewed_by = actor
        proposal.reviewed_at = timezone.now()
        proposal.review_note = (note or '')[:255]
        proposal.save()
    # Approved after the day ended and still not clocked out: propose that too
    # (approved on the day itself: the next morning's run does it).
    try:
        propose_clock_out(proposal.staff, proposal.date)
    except Exception:
        logger.exception('Clock-out proposal failed after approving %s', proposal.pk)
    return record


def _approve_clock_out(proposal, *, actor, note=''):
    reviewer = (actor.get_full_name() or actor.username) if actor else 'a reviewer'
    with transaction.atomic():
        record = (
            Attendance.objects.select_for_update()
            .filter(staff=proposal.staff, date=proposal.date).first()
        )
        if record is None or record.clock_in is None:
            raise ReviewError('They are not clocked in that day.')
        if record.clock_out is not None:
            raise ReviewError(f'Already clocked out at {record.clock_out:%H:%M}.')
        if proposal.proposed_time < record.clock_in:
            raise ReviewError(f'That is before their clock-in at {record.clock_in:%H:%M}.')
        record.clock_out = proposal.proposed_time
        line = (
            f'Clock-out set to {proposal.proposed_time:%H:%M}, their last reading near the office, '
            f'approved by {reviewer}.'
        )
        record.notes = f'{record.notes}\n{line}'.strip() if record.notes else line
        refresh_hours(record)
        record.save()
        proposal.status = WeakGpsClockIn.APPROVED
        proposal.reviewed_by = actor
        proposal.reviewed_at = timezone.now()
        proposal.review_note = (note or '')[:255]
        proposal.save()
    return record


def reject(proposal, *, actor, note=''):
    if proposal.status != WeakGpsClockIn.PENDING:
        raise ReviewError('This has already been reviewed.')
    proposal.status = WeakGpsClockIn.REJECTED
    proposal.reviewed_by = actor
    proposal.reviewed_at = timezone.now()
    proposal.review_note = (note or '')[:255]
    proposal.save()
    return proposal


def _reviewers(tenant):
    from django.contrib.auth import get_user_model
    from branches.views import BranchViewSet
    users = get_user_model().objects.filter(tenant=tenant, is_active=True)
    return [u for u in users if BranchViewSet.capture_exempt(u)]


def end_of_day(day=None):
    """
    Propose for everyone with readings today, then tell each tenant's
    directors/admins how many are waiting for review. Returns the count.
    """
    day = day or attendance_now().date()
    staff_ids = set(StaffLocationPing.objects.filter(date=day).values_list('staff_id', flat=True))
    for staff in Staff.objects.filter(pk__in=staff_ids):
        try:
            propose_for(staff, day)
        except Exception:
            logger.exception('Weak-GPS proposal failed for staff %s on %s', staff.pk, day)

    return _notify_pending(day, WeakGpsClockIn.CLOCK_IN)


def next_morning(day=None):
    """
    Early next morning: for everyone still clocked in from `day` (default
    yesterday), propose a clock-out at their last reading near the office,
    then tell directors/admins. Run then, not at end of office hours, so
    people working late aren't proposed out while still at their desks.
    """
    day = day or (attendance_now().date() - timedelta(days=1))
    open_ids = set(
        Attendance.objects.filter(date=day, clock_in__isnull=False, clock_out__isnull=True)
        .values_list('staff_id', flat=True)
    )
    for staff in Staff.objects.filter(pk__in=open_ids):
        try:
            propose_clock_out(staff, day)
        except Exception:
            logger.exception('Clock-out proposal failed for staff %s on %s', staff.pk, day)
    return _notify_pending(day, WeakGpsClockIn.CLOCK_OUT)


def _notify_pending(day, kind):
    """Notify each tenant's directors/admins of `kind` proposals for `day` waiting for review."""
    from permissions.tasks import _create_notification

    pending = list(
        WeakGpsClockIn.objects.filter(date=day, kind=kind, status=WeakGpsClockIn.PENDING)
        .select_related('staff', 'staff__user', 'staff__tenant')
    )
    by_tenant = {}
    for p in pending:
        by_tenant.setdefault(p.staff.tenant_id, []).append(p)

    def label(p):
        name = (
            (p.staff.user.get_full_name() if p.staff.user else '')
            or f'{p.staff.first_name} {p.staff.last_name}'.strip()
        )
        what = 'in' if p.kind == WeakGpsClockIn.CLOCK_IN else 'out'
        return f'{name} ({what} {p.proposed_time:%H:%M})'

    for items in by_tenant.values():
        tenant = items[0].staff.tenant
        names = ', '.join(label(p) for p in items[:8])
        more = f' and {len(items) - 8} more' if len(items) > 8 else ''
        if kind == WeakGpsClockIn.CLOCK_IN:
            subject = f'{len(items)} weak-GPS clock-in{"s" if len(items) != 1 else ""} to review'
            message = (
                f'Their GPS was too weak to clock them in, but their readings show them at work: '
                f'{names}{more}. Review on HR → Staff Locations.'
            )
        else:
            subject = (
                f'{len(items)} missing clock-out{"s" if len(items) != 1 else ""} from '
                f'{day:%a %d %b} to review'
            )
            message = (
                f'Still clocked in, proposed clock-out at their last reading near the office: '
                f'{names}{more}. Review on HR → Staff Locations ({day:%d %b}).'
            )
        for user in _reviewers(tenant):
            try:
                _create_notification(user, subject, message, related_object=items[0])
            except Exception:
                logger.exception('Could not notify %s about attendance proposals', user)
    return len(pending)
