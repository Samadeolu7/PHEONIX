"""
Nightly absence marking.

For each working day that is over, every staff member with no attendance
record for that day gets one: "on_leave" (linked to the leave request) if
they were on approved leave, otherwise "absent". Payroll already counts
these into the payslip's days absent / days on leave.

A day is skipped entirely when it is:
  - not over yet (today or later), or before ATTENDANCE_ABSENCE_MARKING_START
    (so switching this on never back-fills history);
  - not a working weekday (ATTENDANCE_WORKING_WEEKDAYS, default Mon-Fri);
  - a public holiday for that organisation (hr.PublicHoliday).

A staff member is skipped when they:
  - already have a record for the day (clocked in, entered by HR, or
    deleted by HR - a deleted row is a deliberate decision and is never
    brought back);
  - have no active login (they can't clock in, so "absent" would be unfair);
  - have no branch, joined after that day, or their branch has attendance
    tracking switched off (HRConfig.enable_attendance_tracking).

Safe to run repeatedly: it only ever adds missing records. HR corrects a
wrong "absent" (forgot to clock in but was there) by editing the record.
"""
import logging
from collections import Counter
from datetime import date as date_cls, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction

from hr.services.attendance_clock import attendance_now, attendance_tz

logger = logging.getLogger(__name__)

# The nightly run also re-checks this many past days, so a night the job
# didn't run (server down, beat stopped) is caught up the next night.
CATCH_UP_DAYS = 7

ABSENT_NOTE = 'Marked absent automatically: no clock-in on this working day.'


def marking_start():
    """First day absences may be marked (None = no limit)."""
    raw = getattr(settings, 'ATTENDANCE_ABSENCE_MARKING_START', '') or ''
    try:
        return date_cls.fromisoformat(str(raw).strip()) if str(raw).strip() else None
    except ValueError:
        logger.warning('Ignoring invalid ATTENDANCE_ABSENCE_MARKING_START=%r', raw)
        return None


def working_weekdays():
    """Weekdays that are working days (Monday=0 ... Sunday=6)."""
    raw = getattr(settings, 'ATTENDANCE_WORKING_WEEKDAYS', '0,1,2,3,4')
    if isinstance(raw, (list, tuple, set)):
        parts = raw
    else:
        parts = str(raw).split(',')
    days = set()
    for part in parts:
        try:
            value = int(str(part).strip())
        except ValueError:
            continue
        if 0 <= value <= 6:
            days.add(value)
    return days or {0, 1, 2, 3, 4}


def _tracking_enabled(branch, cache):
    if branch.pk not in cache:
        try:
            from hr.config_models import HRConfig
            cache[branch.pk] = bool(HRConfig.get_for_branch(branch).enable_attendance_tracking)
        except Exception:
            logger.exception('Could not read HR config for branch %s; treating as enabled', branch.pk)
            cache[branch.pk] = True
    return cache[branch.pk]


def mark_absences(day, *, dry_run=False, tenant=None, today=None):
    """
    Fill in missing attendance for one day. Returns counts by outcome:
    'absent' / 'on_leave' (created, or would be with dry_run) and the reasons
    others were skipped; 'skipped' is set when the whole day was skipped.
    """
    from hr.models import Attendance, LeaveRequest, PublicHoliday, Staff

    today = today or attendance_now().date()
    stats = Counter()
    result = {'date': day.isoformat(), 'dry_run': dry_run}
    start = marking_start()

    if day >= today:
        return {**result, 'skipped': 'day_not_over'}
    if start is not None and day < start:
        return {**result, 'skipped': 'before_start_date'}
    if day.weekday() not in working_weekdays():
        return {**result, 'skipped': 'not_a_working_day'}

    staff_qs = (
        Staff.all_objects.all_tenants()
        .filter(is_deleted=False)
        .select_related('user', 'branch')
    )
    if tenant is not None:
        staff_qs = staff_qs.filter(tenant=tenant)

    holiday_tenants = set(
        PublicHoliday.objects.filter(date=day).values_list('tenant_id', flat=True)
    )
    # Including deleted rows: they still hold the (staff, date) slot, and a
    # record HR deleted must not come back as "absent".
    recorded = set(
        Attendance.all_objects.all_tenants().filter(date=day).values_list('staff_id', flat=True)
    )
    leave_by_staff = {}
    for leave in (
        LeaveRequest.all_objects.all_tenants()
        .filter(
            is_deleted=False, status__in=['approved', 'taken'],
            start_date__lte=day, end_date__gte=day,
        )
        .order_by('start_date')
    ):
        leave_by_staff.setdefault(leave.staff_id, leave)

    tz = attendance_tz()
    tracking_cache = {}

    for staff in staff_qs:
        if staff.pk in recorded:
            stats['already_recorded'] += 1
            continue
        if staff.tenant_id in holiday_tenants:
            stats['public_holiday'] += 1
            continue
        user = staff.user
        if user is None or not user.is_active:
            stats['no_active_login'] += 1
            continue
        if staff.branch is None:
            stats['no_branch'] += 1
            continue
        if staff.created_at and staff.created_at.astimezone(tz).date() > day:
            stats['joined_later'] += 1
            continue
        if not _tracking_enabled(staff.branch, tracking_cache):
            stats['tracking_off'] += 1
            continue

        leave = leave_by_staff.get(staff.pk)
        status = 'on_leave' if leave else 'absent'
        if not dry_run:
            try:
                with transaction.atomic():
                    Attendance.objects.create(
                        tenant=staff.tenant,
                        branch=staff.branch,
                        owner=user,
                        staff=staff,
                        date=day,
                        status=status,
                        leave_request=leave,
                        notes=(
                            f'On approved leave ({leave.reference_number}).' if leave else ABSENT_NOTE
                        ),
                    )
            except IntegrityError:
                # Clocked in or entered by HR while this ran.
                stats['already_recorded'] += 1
                continue
        stats[status] += 1

    return {**result, **dict(stats)}


def mark_recent_absences(*, today=None, days=CATCH_UP_DAYS, dry_run=False):
    """The nightly run: the last `days` days up to yesterday, oldest first."""
    today = today or attendance_now().date()
    results = [
        mark_absences(today - timedelta(days=back), today=today, dry_run=dry_run)
        for back in range(days, 0, -1)
    ]
    for item in results:
        if item.get('absent') or item.get('on_leave'):
            logger.info('Absence marking %s', item)
    return results
