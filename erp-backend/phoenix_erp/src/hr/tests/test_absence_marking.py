"""Nightly absence marking (hr/services/absence_marking.py) and public holidays."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from branches.models import Branch
from hr.models import Attendance, LeaveRequest, LeaveType, PublicHoliday, Staff
from hr.services.absence_marking import mark_absences, mark_recent_absences
from users.models import Tenant

User = get_user_model()
LAGOS = ZoneInfo('Africa/Lagos')

MONDAY = date(2026, 12, 14)
TUESDAY = MONDAY + timedelta(days=1)
SATURDAY = date(2026, 12, 12)


@override_settings(
    ATTENDANCE_TIME_ZONE='Africa/Lagos',
    ATTENDANCE_ABSENCE_MARKING_START='',
    ATTENDANCE_WORKING_WEEKDAYS='0,1,2,3,4',
)
class AbsenceMarkingTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Absence Co', slug='absence-co')
        self.branch = Branch.objects.create(name='Head Office', code='AB1', tenant=self.tenant)
        self.ada = self._staff('ada')
        self.bola = self._staff('bola')

    def _staff(self, username, **user_fields):
        user = User.objects.create_user(
            username=username, email=f'{username}@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, **user_fields,
        )
        staff, _ = Staff.objects.update_or_create(
            user=user,
            defaults=dict(first_name=username.title(), last_name='X', branch=self.branch,
                          tenant=self.tenant, owner=user),
        )
        # Employed long before the days these tests mark.
        Staff.all_objects.all_tenants().filter(pk=staff.pk).update(
            created_at=datetime(2026, 1, 1, tzinfo=LAGOS)
        )
        return Staff.all_objects.all_tenants().get(pk=staff.pk)

    def _mark(self, day=MONDAY, **kwargs):
        return mark_absences(day, today=kwargs.pop('today', TUESDAY), tenant=self.tenant, **kwargs)

    def _status(self, staff, day=MONDAY):
        record = Attendance.all_objects.all_tenants().filter(staff=staff, date=day).first()
        return record.status if record else None

    def _leave(self, staff, status, start=MONDAY, end=MONDAY):
        leave_type, _ = LeaveType.all_objects.get_or_create(
            code='AL', branch=self.branch,
            defaults={'name': 'Annual', 'tenant': self.tenant},
        )
        return LeaveRequest.objects.create(
            reference_number=f'LV-{staff.pk}-{status}', staff=staff, leave_type=leave_type,
            start_date=start, end_date=end, num_days=1, reason='Rest', status=status,
            tenant=self.tenant, branch=self.branch,
        )

    def test_no_show_on_a_working_day_is_marked_absent(self):
        Attendance.objects.create(
            staff=self.bola, date=MONDAY, clock_in=time(8, 10), status='present',
            tenant=self.tenant, branch=self.branch,
        )
        result = self._mark()
        self.assertEqual(self._status(self.ada), 'absent')
        self.assertEqual(self._status(self.bola), 'present')  # untouched
        self.assertEqual(result['absent'], 1)
        record = Attendance.objects.get(staff=self.ada, date=MONDAY)
        self.assertIsNone(record.clock_in)
        self.assertEqual(record.branch, self.branch)
        self.assertIn('no clock-in', record.notes)

    def test_running_twice_adds_nothing_the_second_time(self):
        self._mark()
        second = self._mark()
        self.assertNotIn('absent', second)
        self.assertEqual(second['already_recorded'], 2)
        self.assertEqual(Attendance.all_objects.all_tenants().filter(date=MONDAY).count(), 2)

    def test_weekends_are_skipped(self):
        result = self._mark(day=SATURDAY, today=MONDAY)
        self.assertEqual(result['skipped'], 'not_a_working_day')
        self.assertIsNone(self._status(self.ada, SATURDAY))

    @override_settings(ATTENDANCE_WORKING_WEEKDAYS='0,1,2,3,4,5')
    def test_saturday_counts_when_configured_as_a_working_day(self):
        self._mark(day=SATURDAY, today=MONDAY)
        self.assertEqual(self._status(self.ada, SATURDAY), 'absent')

    def test_public_holidays_are_skipped_for_that_organisation_only(self):
        PublicHoliday.objects.create(tenant=self.tenant, date=MONDAY, name='Holiday')
        other = Tenant.objects.create(name='Elsewhere', slug='elsewhere')
        PublicHoliday.objects.create(tenant=other, date=TUESDAY, name='Not ours')
        self._mark()
        self.assertIsNone(self._status(self.ada))
        self._mark(day=TUESDAY, today=TUESDAY + timedelta(days=1))
        self.assertEqual(self._status(self.ada, TUESDAY), 'absent')

    def test_approved_leave_is_recorded_as_on_leave_but_pending_leave_is_not(self):
        approved = self._leave(self.ada, 'approved', start=MONDAY - timedelta(days=2), end=TUESDAY)
        self._leave(self.bola, 'submitted')
        self._mark()
        record = Attendance.objects.get(staff=self.ada, date=MONDAY)
        self.assertEqual(record.status, 'on_leave')
        self.assertEqual(record.leave_request, approved)
        self.assertEqual(self._status(self.bola), 'absent')

    def test_a_record_hr_deleted_is_not_brought_back(self):
        record = Attendance.objects.create(
            staff=self.ada, date=MONDAY, status='present', tenant=self.tenant, branch=self.branch,
        )
        Attendance.all_objects.all_tenants().filter(pk=record.pk).update(is_deleted=True)
        self._mark()
        record.refresh_from_db()
        self.assertTrue(record.is_deleted)
        self.assertEqual(record.status, 'present')

    def test_staff_who_cannot_clock_in_are_skipped(self):
        self.ada.user.is_active = False
        self.ada.user.save(update_fields=['is_active'])
        no_login = Staff.objects.create(
            first_name='No', last_name='Login', branch=self.branch, tenant=self.tenant,
        )
        result = self._mark()
        self.assertIsNone(self._status(self.ada))
        self.assertIsNone(self._status(no_login))
        self.assertEqual(result['no_active_login'], 2)
        self.assertEqual(self._status(self.bola), 'absent')

    def test_days_before_they_joined_are_skipped(self):
        Staff.all_objects.all_tenants().filter(pk=self.ada.pk).update(
            created_at=datetime(2026, 12, 15, 9, 0, tzinfo=LAGOS)
        )
        result = self._mark()
        self.assertIsNone(self._status(self.ada))
        self.assertEqual(result['joined_later'], 1)

    def test_branch_with_attendance_tracking_off_is_skipped(self):
        from hr.config_models import HRConfig
        config = HRConfig.get_for_branch(self.branch)
        config.enable_attendance_tracking = False
        config.save()
        result = self._mark()
        self.assertIsNone(self._status(self.ada))
        self.assertEqual(result['tracking_off'], 2)

    def test_today_and_days_before_the_start_date_are_never_marked(self):
        self.assertEqual(self._mark(today=MONDAY)['skipped'], 'day_not_over')
        with override_settings(ATTENDANCE_ABSENCE_MARKING_START='2026-12-15'):
            self.assertEqual(self._mark()['skipped'], 'before_start_date')
        self.assertIsNone(self._status(self.ada))

    def test_dry_run_saves_nothing(self):
        result = self._mark(dry_run=True)
        self.assertEqual(result['absent'], 2)
        self.assertFalse(Attendance.all_objects.all_tenants().filter(date=MONDAY).exists())

    def test_nightly_run_catches_up_missed_working_days(self):
        # Run on Wednesday 16th: covers the 9th..15th; the weekend is skipped.
        mark_recent_absences(today=date(2026, 12, 16))
        marked = set(
            Attendance.objects.filter(staff=self.ada, status='absent').values_list('date', flat=True)
        )
        self.assertEqual(marked, {
            date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11),
            date(2026, 12, 14), date(2026, 12, 15),
        })

    def test_command_dry_run_reports_counts(self):
        from io import StringIO
        out = StringIO()
        call_command('mark_absences', '--date', MONDAY.isoformat(), '--dry-run', stdout=out)
        self.assertIn('Would mark', out.getvalue())
        self.assertFalse(Attendance.all_objects.all_tenants().filter(date=MONDAY).exists())


class PublicHolidayApiTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Holiday Co', slug='holiday-co')
        self.branch = Branch.objects.create(name='Head Office', code='HB1', tenant=self.tenant)
        self.director = User.objects.create_user(
            username='boss', email='b@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_system_admin=True,
        )
        self.worker = User.objects.create_user(
            username='worker', email='w@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_hr_can_add_list_and_remove_holidays(self):
        c = self.client_for(self.director)
        r = c.post('/api/hr/attendance/public-holidays/',
                   {'date': '2026-12-25', 'name': 'Christmas Day'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        dup = c.post('/api/hr/attendance/public-holidays/',
                     {'date': '2026-12-25', 'name': 'Again'}, format='json')
        self.assertEqual(dup.status_code, 400)
        listed = c.get('/api/hr/attendance/public-holidays/', {'year': 2026})
        self.assertEqual([h['name'] for h in listed.data], ['Christmas Day'])
        gone = c.delete(f"/api/hr/attendance/public-holidays/{r.data['id']}/")
        self.assertEqual(gone.status_code, 204)
        self.assertFalse(PublicHoliday.objects.exists())

    def test_staff_without_attendance_permission_cannot_change_holidays(self):
        r = self.client_for(self.worker).post(
            '/api/hr/attendance/public-holidays/', {'date': '2026-12-25', 'name': 'X'}, format='json'
        )
        self.assertEqual(r.status_code, 403)
