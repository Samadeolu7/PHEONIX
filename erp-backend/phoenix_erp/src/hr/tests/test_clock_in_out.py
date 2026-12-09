"""
Staff clock-in / clock-out: self-service, local-time days, GPS fence with
phone-accuracy allowance, hours/overtime, and the office-location guard.
"""
from datetime import datetime, time
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from branches.models import Branch
from hr.models import Attendance, Staff
from hr.utils import validate_attendance_location
from users.models import Tenant

User = get_user_model()

LAGOS = ZoneInfo('Africa/Lagos')
# Office at Lagos; ~0.0045 deg latitude ≈ 500 m north of it.
OFFICE = (Decimal('6.524400'), Decimal('3.379200'))
INSIDE = {'latitude': 6.5246, 'longitude': 3.3792}          # ~22 m
JUST_OUTSIDE = {'latitude': 6.5280, 'longitude': 3.3792}    # ~400 m
FAR = {'latitude': 6.6000, 'longitude': 3.3792}             # ~8.4 km


def at(y, m, d, hh, mm):
    """Patch target returning a fixed Lagos-local 'now' for the clock service."""
    return datetime(y, m, d, hh, mm, tzinfo=LAGOS)


@override_settings(ATTENDANCE_TIME_ZONE='Africa/Lagos')
class ClockInOutTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Clock Co')
        self.branch = Branch.objects.create(
            name='Head Office', code='HO1', tenant=self.tenant,
            latitude=OFFICE[0], longitude=OFFICE[1], attendance_radius_meters=200,
        )
        # Plain staff member: no role, no HR page permissions.
        self.user = User.objects.create_user(
            username='worker', email='w@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        self.staff, _ = Staff.objects.update_or_create(
            user=self.user,
            defaults=dict(first_name='Ada', last_name='Obi', department='Ops',
                          position='Teller', branch=self.branch, tenant=self.tenant,
                          owner=self.user),
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _now(self, dt):
        return patch('hr.services.attendance_clock.timezone.now', return_value=dt)

    def test_staff_can_clock_themselves_in_without_hr_permission(self):
        with self._now(at(2026, 11, 27, 8, 5)):
            r = self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        rec = Attendance.objects.get(staff=self.staff)
        self.assertEqual(rec.clock_in, time(8, 5))
        self.assertEqual(rec.branch, self.branch)

    def test_day_and_time_are_local_not_utc(self):
        # 00:30 in Lagos is 23:30 UTC the previous day.
        with self._now(at(2026, 11, 27, 0, 30)):
            self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
        rec = Attendance.objects.get(staff=self.staff)
        self.assertEqual(rec.date.isoformat(), '2026-11-27')
        self.assertEqual(rec.clock_in, time(0, 30))

    def test_client_supplied_date_is_ignored(self):
        with self._now(at(2026, 11, 27, 8, 0)):
            self.client.post(reverse('hr:attendance-clock-in'),
                             {**INSIDE, 'date': '2026-01-01'}, format='json')
        self.assertEqual(Attendance.objects.get(staff=self.staff).date.isoformat(), '2026-11-27')

    def test_cannot_clock_in_someone_else_without_permission(self):
        other_user = User.objects.create_user(
            username='other', email='o@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        other = Staff.objects.get(user=other_user)
        r = self.client.post(reverse('hr:attendance-clock-in'),
                             {**INSIDE, 'staff': other.pk}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Attendance.objects.filter(staff=other).exists())

    def test_far_away_is_rejected(self):
        r = self.client.post(reverse('hr:attendance-clock-in'), FAR, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.data['requires_gps'])
        self.assertIn('Head Office', r.data['error'])

    def test_missing_location_is_rejected_when_branch_has_one(self):
        r = self.client.post(reverse('hr:attendance-clock-in'), {}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_gps_accuracy_gives_room_for_imprecise_phones(self):
        # ~400 m away, radius 200 m: rejected with a precise fix ...
        r = self.client.post(reverse('hr:attendance-clock-in'),
                             {**JUST_OUTSIDE, 'accuracy': 10}, format='json')
        self.assertEqual(r.status_code, 400)
        # ... accepted when the phone says it's only accurate to ±250 m.
        r = self.client.post(reverse('hr:attendance-clock-in'),
                             {**JUST_OUTSIDE, 'accuracy': 250}, format='json')
        self.assertEqual(r.status_code, 201, r.data)

    def test_accuracy_allowance_is_capped(self):
        ok, _, msg = validate_attendance_location(self.branch, FAR['latitude'], FAR['longitude'],
                                                  accuracy_m=50000)
        self.assertFalse(ok)
        self.assertIn('accurate to about', msg)

    def test_no_branch_location_skips_gps(self):
        self.branch.latitude = None
        self.branch.longitude = None
        self.branch.save()
        r = self.client.post(reverse('hr:attendance-clock-in'), {}, format='json')
        self.assertEqual(r.status_code, 201, r.data)

    def test_clock_out_records_hours_and_overtime(self):
        with self._now(at(2026, 11, 27, 8, 0)):
            self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
        with self._now(at(2026, 11, 27, 18, 30)):
            r = self.client.post(reverse('hr:attendance-clock-out'), INSIDE, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        rec = Attendance.objects.get(staff=self.staff)
        self.assertEqual(rec.clock_out, time(18, 30))
        self.assertEqual(rec.hours_worked, Decimal('10.50'))
        self.assertEqual(rec.overtime_hours, Decimal('2.50'))

    def test_overnight_shift_clocks_out_of_yesterdays_record(self):
        with self._now(at(2026, 11, 27, 22, 0)):
            self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
        with self._now(at(2026, 11, 28, 6, 0)):
            r = self.client.post(reverse('hr:attendance-clock-out'), INSIDE, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        rec = Attendance.objects.get(staff=self.staff)
        self.assertEqual(rec.hours_worked, Decimal('8.00'))

    def test_double_clock_in_and_out(self):
        with self._now(at(2026, 11, 27, 8, 0)):
            self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
            r = self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
            self.assertEqual(r.status_code, 400)
            self.assertIn('08:00', r.data['error'])
            self.client.post(reverse('hr:attendance-clock-out'), INSIDE, format='json')
            r = self.client.post(reverse('hr:attendance-clock-out'), INSIDE, format='json')
            self.assertEqual(r.status_code, 400)

    def test_clock_out_without_clock_in(self):
        r = self.client.post(reverse('hr:attendance-clock-out'), INSIDE, format='json')
        self.assertEqual(r.status_code, 404)

    def test_record_keyed_in_by_hr_does_not_block_clock_in(self):
        # HR pre-created today's row (different owner, no clock_in).
        hr_user = User.objects.create_user(
            username='hr', email='h@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_system_admin=True,
        )
        with self._now(at(2026, 11, 27, 9, 0)):
            Attendance.objects.create(staff=self.staff, date='2026-11-27', owner=hr_user,
                                      branch=self.branch, tenant=self.tenant, status='absent')
            r = self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Attendance.objects.get(staff=self.staff).status, 'present')

    def test_soft_deleted_record_is_revived(self):
        with self._now(at(2026, 11, 27, 9, 0)):
            Attendance.objects.create(staff=self.staff, date='2026-11-27', clock_in=time(7, 0),
                                      branch=self.branch, tenant=self.tenant, is_deleted=True)
            r = self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        rec = Attendance.objects.get(staff=self.staff)
        self.assertEqual(rec.clock_in, time(9, 0))

    def test_my_status(self):
        with self._now(at(2026, 11, 27, 8, 0)):
            self.client.post(reverse('hr:attendance-clock-in'), INSIDE, format='json')
        with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 11, 27, 9, 0)):
            r = self.client.get(reverse('hr:attendance-my-status'))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data['is_clocked_in'])
        self.assertEqual(r.data['date'], '2026-11-27')
        self.assertTrue(r.data['branch']['has_location'])
        self.assertEqual(r.data['branch']['attendance_radius_meters'], 200)


class OfficeLocationPermissionTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Loc Co')
        self.branch = Branch.objects.create(name='Ikeja', code='IK1', tenant=self.tenant)
        self.staff_user = User.objects.create_user(
            username='plain', email='p@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        self.admin = User.objects.create_user(
            username='admin', email='a@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_system_admin=True,
        )
        self.url = reverse('branch-detail', args=[self.branch.pk]) if self._has_route('branch-detail') \
            else f'/api/branches/{self.branch.pk}/'

    @staticmethod
    def _has_route(name):
        try:
            reverse(name, args=[1])
            return True
        except Exception:
            return False

    def test_plain_staff_cannot_move_the_office(self):
        c = APIClient()
        c.force_authenticate(self.staff_user)
        r = c.patch(self.url, {'latitude': 6.5, 'longitude': 3.3}, format='json')
        self.assertEqual(r.status_code, 403)
        self.branch.refresh_from_db()
        self.assertIsNone(self.branch.latitude)

    def test_admin_sets_location_with_full_precision_coordinates(self):
        c = APIClient()
        c.force_authenticate(self.admin)
        r = c.patch(self.url, {'latitude': 6.524412345678901, 'longitude': 3.379198765432101,
                               'attendance_radius_meters': 150}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.latitude, Decimal('6.524412'))
        self.assertEqual(self.branch.longitude, Decimal('3.379199'))
        self.assertEqual(self.branch.attendance_radius_meters, 150)


class BranchLocationCaptureTests(TestCase):
    """
    A director opens a capture request; every staff member at the branch
    must send a reading before using the app, until the director closes it.
    """

    def setUp(self):
        self.tenant = Tenant.objects.create(name='Cap Co')
        self.branch = Branch.objects.create(name='Yaba', code='YB1', tenant=self.tenant)
        self.other_branch = Branch.objects.create(name='Lekki', code='LK1', tenant=self.tenant)
        self.director = User.objects.create_user(
            username='dir', email='d@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_system_admin=True,
        )
        self.staff_user = User.objects.create_user(
            username='yaba_staff', email='y@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        self.staff_user2 = User.objects.create_user(
            username='yaba_staff2', email='y2@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        self.lekki_user = User.objects.create_user(
            username='lekki_staff', email='l@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.other_branch,
        )
        self.fix = {'latitude': 6.509876543210, 'longitude': 3.371234567890, 'accuracy': 12}

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _capture(self, user, branch=None, **data):
        branch = branch or self.branch
        return self._client(user).post(
            f'/api/branches/{branch.pk}/capture-location/', {**self.fix, **data}, format='json'
        )

    def _request(self, user, **data):
        return self._client(user).post(
            f'/api/branches/{self.branch.pk}/request-location-capture/', data, format='json'
        )

    def _status(self, user):
        return self._client(user).get('/api/branches/location-capture-status/').data

    def test_staff_cannot_capture_without_a_request(self):
        self.assertEqual(self._capture(self.staff_user).status_code, 403)
        self.branch.refresh_from_db()
        self.assertIsNone(self.branch.latitude)

    def test_only_directors_can_open_a_request(self):
        self.assertEqual(self._request(self.staff_user).status_code, 403)
        r = self._request(self.director)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data['location_capture_open'])

    def test_staff_at_the_branch_are_held_until_they_send_a_reading(self):
        self.assertFalse(self._status(self.staff_user)['required'])
        self._request(self.director)
        status_ = self._status(self.staff_user)
        self.assertTrue(status_['required'])
        self.assertEqual(status_['branch']['name'], 'Yaba')
        # Other branches and directors are never held.
        self.assertFalse(self._status(self.lekki_user)['required'])
        self.assertFalse(self._status(self.director)['required'])

        r = self._capture(self.staff_user)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(self._status(self.staff_user)['required'])
        # Their colleague is still held: the request stays open.
        self.assertTrue(self._status(self.staff_user2)['required'])
        self.branch.refresh_from_db()
        self.assertTrue(self.branch.location_capture_open)
        self.assertEqual(self.branch.latitude, Decimal('6.509877'))
        self.assertEqual(self.branch.location_accuracy_meters, 12)
        self.assertEqual(self.branch.location_captured_by, self.staff_user)

    def test_most_precise_reading_becomes_the_point(self):
        self._request(self.director)
        self._capture(self.staff_user, latitude=6.5, accuracy=40)
        self._capture(self.staff_user2, latitude=6.6, accuracy=8)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.latitude, Decimal('6.600000'))
        self.assertEqual(self.branch.location_captured_by, self.staff_user2)
        # A later, less precise reading doesn't replace it.
        self._capture(self.staff_user, latitude=6.7, accuracy=30)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.latitude, Decimal('6.600000'))

    def test_director_sees_readings_and_can_pick_one(self):
        self._request(self.director)
        self._capture(self.staff_user, latitude=6.5, accuracy=40)
        self._capture(self.staff_user2, latitude=6.6, accuracy=8)
        c = self._client(self.director)
        data = c.get(f'/api/branches/{self.branch.pk}/location-readings/').data
        self.assertEqual(len(data['readings']), 2)
        self.assertTrue(data['readings'][0]['is_current_point'])
        other = data['readings'][1]
        self.assertGreater(other['distance_from_point_meters'], 10000)
        r = c.post(f'/api/branches/{self.branch.pk}/use-location-reading/',
                   {'reading_id': other['id']}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.latitude, Decimal('6.500000'))
        # Staff can't see or pick readings.
        self.assertEqual(self._client(self.staff_user).get(
            f'/api/branches/{self.branch.pk}/location-readings/').status_code, 403)

    def test_closing_the_request_releases_everyone(self):
        self._request(self.director)
        self.assertTrue(self._status(self.staff_user2)['required'])
        r = self._request(self.director, close=True)
        self.assertFalse(r.data['location_capture_open'])
        self.assertFalse(self._status(self.staff_user2)['required'])
        self.assertEqual(self._capture(self.staff_user).status_code, 403)

    def test_reopening_asks_everyone_again(self):
        self._request(self.director)
        self._capture(self.staff_user)
        self._request(self.director, close=True)
        self._request(self.director)
        self.assertTrue(self._status(self.staff_user)['required'])

    def test_staff_of_another_branch_cannot_capture(self):
        self._request(self.director)
        self.assertEqual(self._capture(self.lekki_user).status_code, 403)

    def test_imprecise_fix_is_refused_and_staff_stay_held(self):
        self._request(self.director)
        r = self._capture(self.staff_user, accuracy=450)
        self.assertEqual(r.status_code, 400)
        self.assertIn('accurate to about 450 m', r.data['error'])
        self.assertTrue(self._status(self.staff_user)['required'])
        self.branch.refresh_from_db()
        self.assertIsNone(self.branch.latitude)

    def test_director_can_set_point_any_time(self):
        self.assertEqual(self._capture(self.director, branch=self.other_branch).status_code, 200)
        self.other_branch.refresh_from_db()
        self.assertEqual(self.other_branch.latitude, Decimal('6.509877'))

    def test_my_status_shows_capture_needed(self):
        Staff.objects.filter(user=self.staff_user).update(branch=self.branch, tenant=self.tenant)
        c = self._client(self.staff_user)
        self.assertFalse(c.get(reverse('hr:attendance-my-status')).data['branch']['location_capture_needed'])
        self._request(self.director)
        self.assertTrue(c.get(reverse('hr:attendance-my-status')).data['branch']['location_capture_needed'])
        self._capture(self.staff_user)
        self.assertFalse(c.get(reverse('hr:attendance-my-status')).data['branch']['location_capture_needed'])

    # --- staff on a temporary grant, and roles that can see every branch ---

    def _grant(self, user, branch):
        from permissions.models import UserPermissionOverride
        UserPermissionOverride.objects.create(
            user=user, target_branch=branch, expiry_type='permanent', grant_reason='cover',
        )

    def _status_in(self, user, branch):
        return self._client(user).get(
            '/api/branches/location-capture-status/', HTTP_X_BRANCH_ID=str(branch.pk)
        ).data

    def test_staff_switched_in_on_a_temporary_grant_are_held(self):
        self._grant(self.lekki_user, self.branch)
        self._request(self.director)
        # At her own branch she isn't asked; switched into Yaba she is.
        self.assertFalse(self._status(self.lekki_user)['required'])
        status_ = self._status_in(self.lekki_user, self.branch)
        self.assertTrue(status_['required'])
        self.assertEqual(status_['branch']['id'], self.branch.pk)
        r = self._client(self.lekki_user).post(
            f'/api/branches/{self.branch.pk}/capture-location/', self.fix, format='json',
            HTTP_X_BRANCH_ID=str(self.branch.pk),
        )
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(self._status_in(self.lekki_user, self.branch)['required'])

    def test_a_role_that_sees_every_branch_is_still_held_unless_director(self):
        from users.models import Role
        ops = Role.objects.create(tenant=self.tenant, name='Operations Officer', default_scope='global')
        dir_role = Role.objects.create(tenant=self.tenant, name='Director', default_scope='global')
        ops_user = User.objects.create_user(
            username='ops', email='o@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.other_branch,
        )
        ops_user.roles.add(ops)
        role_director = User.objects.create_user(
            username='dir2', email='d2@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        role_director.roles.add(dir_role)
        self._request(self.director)
        self.assertTrue(self._status_in(ops_user, self.branch)['required'])
        self.assertFalse(self._status_in(role_director, self.branch)['required'])
        # Capturing lifts it for them too.
        r = self._client(ops_user).post(
            f'/api/branches/{self.branch.pk}/capture-location/', self.fix, format='json',
            HTTP_X_BRANCH_ID=str(self.branch.pk),
        )
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(self._status_in(ops_user, self.branch)['required'])

    def test_director_sees_who_is_still_to_send_a_reading(self):
        self._grant(self.lekki_user, self.branch)
        self._request(self.director)
        self._capture(self.staff_user)
        data = self._client(self.director).get(
            f'/api/branches/{self.branch.pk}/location-readings/'
        ).data
        pending = {p['name']: p['temporary'] for p in data['still_to_send']}
        self.assertEqual(pending, {'yaba_staff2': False, 'lekki_staff': True})


@override_settings(ATTENDANCE_TIME_ZONE='Africa/Lagos', OFFICE_HOURS_START='08:30', OFFICE_HOURS_END='17:30')
class OfficeHoursLocationLogTests(TestCase):
    """Audit-only location readings during office hours."""

    def setUp(self):
        self.tenant = Tenant.objects.create(name='Track Co')
        self.branch = Branch.objects.create(
            name='Head Office', code='HO9', tenant=self.tenant,
            latitude=OFFICE[0], longitude=OFFICE[1], attendance_radius_meters=200,
        )
        self.user = User.objects.create_user(
            username='walker', email='wk@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        self.staff, _ = Staff.objects.update_or_create(
            user=self.user,
            defaults=dict(first_name='Bola', last_name='Ade', department='Ops',
                          position='Teller', branch=self.branch, tenant=self.tenant,
                          owner=self.user),
        )
        self.director = User.objects.create_user(
            username='boss', email='b@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_system_admin=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _ping(self, when, pos, accuracy=20):
        with patch('hr.services.attendance_clock.timezone.now', return_value=when):
            return self.client.post(
                '/api/hr/attendance/location-ping/', {**pos, 'accuracy': accuracy}, format='json'
            ).data

    def _log(self, user, when, **params):
        c = APIClient()
        c.force_authenticate(user)
        with patch('hr.services.attendance_clock.timezone.now', return_value=when):
            return c.get('/api/hr/attendance/location-log/', params)

    def _roads(self, user, chains):
        c = APIClient()
        c.force_authenticate(user)
        return c.post('/api/hr/attendance/location-roads/', {'chains': chains}, format='json')

    def test_readings_recorded_only_during_office_hours(self):
        from hr.models import StaffLocationPing
        self.assertEqual(self._ping(at(2026, 12, 7, 8, 0), INSIDE)['reason'], 'outside_office_hours')
        self.assertEqual(self._ping(at(2026, 12, 7, 17, 30), INSIDE)['reason'], 'outside_office_hours')
        self.assertTrue(self._ping(at(2026, 12, 7, 8, 30), INSIDE)['recorded'])
        # Too soon after the last one: dropped.
        self.assertEqual(self._ping(at(2026, 12, 7, 8, 31), FAR)['reason'], 'too_soon')
        self.assertTrue(self._ping(at(2026, 12, 7, 9, 0), FAR)['recorded'])
        pings = list(StaffLocationPing.objects.filter(staff=self.staff))
        self.assertEqual([p.in_office for p in pings], [True, False])
        self.assertLess(pings[0].distance_meters, 50)
        self.assertGreater(pings[1].distance_meters, 8000)
        self.assertEqual(pings[0].date.isoformat(), '2026-12-07')

    def test_readings_never_touch_attendance(self):
        self._ping(at(2026, 12, 7, 9, 0), INSIDE)
        self.assertFalse(Attendance.objects.filter(staff=self.staff).exists())

    def test_no_office_point_means_distance_unknown(self):
        from hr.models import StaffLocationPing
        Branch.objects.filter(pk=self.branch.pk).update(latitude=None, longitude=None)
        self.assertTrue(self._ping(at(2026, 12, 7, 9, 0), INSIDE)['recorded'])
        p = StaffLocationPing.objects.get(staff=self.staff)
        self.assertIsNone(p.in_office)
        self.assertIsNone(p.distance_meters)

    def test_director_sees_the_days_log_and_staff_cannot(self):
        self._ping(at(2026, 12, 7, 9, 0), INSIDE)
        self._ping(at(2026, 12, 7, 11, 0), FAR)
        r = self._log(self.user, at(2026, 12, 7, 12, 0))
        self.assertEqual(r.status_code, 403)
        r = self._log(self.director, at(2026, 12, 7, 12, 0), date='2026-12-07')
        self.assertEqual(r.status_code, 200, r.data)
        row = next(s for s in r.data['staff'] if s['staff_id'] == self.staff.pk)
        self.assertEqual(row['readings_count'], 2)
        self.assertEqual(row['in_office_count'], 1)
        self.assertEqual(row['away_count'], 1)
        self.assertEqual((row['first_seen'], row['last_seen']), ('09:00', '11:00'))
        self.assertFalse(row['last_in_office'])
        self.assertEqual(r.data['office_hours']['start'], '08:30')
        # The map view needs each office point and its clock-in radius.
        points = {b['id']: b for b in r.data['branches']}
        self.assertIn(self.branch.pk, points)
        self.assertEqual(points[self.branch.pk]['name'], 'Head Office')
        self.assertAlmostEqual(float(points[self.branch.pk]['latitude']), float(OFFICE[0]), places=6)
        self.assertEqual(points[self.branch.pk]['attendance_radius_meters'], 200)

    CHAIN = [{'id': '1:0', 'points': [[6.5244, 3.3792], [6.5250, 3.3800]]}]

    @override_settings(
        LOCATION_ROUTING_ENABLED=True,
        LOCATION_ROUTING_BASE_URL='https://osrm.test',
    )
    def test_roads_endpoint_routes_the_chains_it_is_given(self):
        routed = [{'id': '1:0', 'legs': [[[6.5244, 3.3792], [6.5250, 3.3800]]]}]
        with patch('hr.services.road_matching.route_chains', return_value=routed) as route:
            r = self._roads(self.director, self.CHAIN)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data['enabled'])
        self.assertEqual(r.data['provider'], 'OpenStreetMap routing')
        self.assertEqual(r.data['chains'], routed)
        route.assert_called_once()

    def test_roads_endpoint_needs_the_same_permission_as_the_log(self):
        self.assertEqual(self._roads(self.user, self.CHAIN).status_code, 403)

    def test_roads_endpoint_rejects_malformed_chains(self):
        r = self._roads(self.director, [{'id': 'x', 'points': [[999, 3.3], [6.5, 3.3]]}])
        self.assertEqual(r.status_code, 400)

    @override_settings(LOCATION_ROUTING_ENABLED=False)
    def test_roads_endpoint_reports_when_routing_is_off(self):
        r = self._roads(self.director, self.CHAIN)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(r.data['enabled'])
        self.assertEqual(r.data['chains'], [])

    def test_my_status_reports_office_hours(self):
        with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 12, 7, 10, 0)):
            data = self.client.get(reverse('hr:attendance-my-status')).data
        self.assertEqual(data['office_hours'], {'start': '08:30', 'end': '17:30', 'now_within': True})

    # --- offline readings, stop events and gaps ---

    def _event(self, when, event):
        with patch('hr.services.attendance_clock.timezone.now', return_value=when):
            return self.client.post(
                '/api/hr/attendance/tracking-event/', {'event': event}, format='json'
            ).data

    def test_reading_taken_offline_is_stored_at_its_own_time(self):
        from hr.models import StaffLocationPing
        taken = at(2026, 12, 7, 9, 30)
        with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 12, 7, 10, 0)):
            r = self.client.post('/api/hr/attendance/location-ping/', {
                **INSIDE, 'accuracy': 20, 'taken_at': taken.isoformat(),
            }, format='json').data
        self.assertTrue(r['recorded'], r)
        p = StaffLocationPing.objects.get(staff=self.staff)
        self.assertTrue(p.sent_late)
        self.assertEqual(p.recorded_at, taken)
        # Too old, or in the future: refused.
        with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 12, 7, 23, 0)):
            r = self.client.post('/api/hr/attendance/location-ping/', {
                **INSIDE, 'taken_at': at(2026, 12, 7, 9, 0).isoformat(),
            }, format='json').data
        self.assertEqual(r['reason'], 'invalid')

    def test_tracking_events(self):
        from hr.models import StaffTrackingEvent
        self.assertTrue(self._event(at(2026, 12, 7, 9, 0), 'closed')['recorded'])
        self.assertEqual(self._event(at(2026, 12, 7, 9, 0), 'closed')['reason'], 'duplicate')
        self.assertEqual(self._event(at(2026, 12, 7, 9, 0), 'hacked')['reason'], 'invalid')
        self.assertEqual(self._event(at(2026, 12, 7, 19, 0), 'closed')['reason'], 'outside_office_hours')
        self.assertEqual(StaffTrackingEvent.objects.filter(staff=self.staff).count(), 1)

    def test_visiting_staff_with_location_blocked_are_listed(self):
        """Someone from another branch working here on a temporary grant shows
        up for this branch even with no readings (location blocked)."""
        from permissions.models import UserPermissionOverride
        from hr.models import StaffTrackingEvent
        other = Branch.objects.create(name='Ikeja', code='IK9', tenant=self.tenant)
        visitor = User.objects.create_user(
            username='visitor', email='v@x.com', password='pw12345678',
            tenant=self.tenant, branch=other,
        )
        v_staff, _ = Staff.objects.update_or_create(
            user=visitor,
            defaults=dict(first_name='Tola', last_name='Visit', department='Ops', position='Teller',
                          branch=other, tenant=self.tenant, owner=visitor),
        )
        now = at(2026, 12, 7, 10, 0)

        def rows():
            return self._log(self.director, now, date='2026-12-07', branch=self.branch.pk).data['staff']

        self.assertNotIn(v_staff.pk, {r['staff_id'] for r in rows()})
        # On a temporary grant to this branch: listed (today).
        g = UserPermissionOverride.objects.create(
            user=visitor, target_branch=self.branch, expiry_type='permanent', grant_reason='cover',
        )
        self.assertIn(v_staff.pk, {r['staff_id'] for r in rows()})
        # Grant gone, but "location blocked" was reported from here today: still listed.
        g.delete()
        StaffTrackingEvent.objects.create(
            staff=v_staff, branch=self.branch, event='location_blocked', detail='x',
            recorded_at=now, date=now.date(),
        )
        row = next(r for r in rows() if r['staff_id'] == v_staff.pk)
        self.assertEqual(row['branch_name'], 'Ikeja')
        self.assertEqual([e['event'] for e in row['events']], ['location_blocked'])

    def test_director_can_exempt_one_person_from_the_location_screens(self):
        def status_at(day_hh):
            with patch('hr.services.attendance_clock.timezone.now', return_value=day_hh):
                return self.client.get(reverse('hr:attendance-my-status')).data

        def exempt(user, **data):
            c = APIClient()
            c.force_authenticate(user)
            with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 12, 7, 10, 0)):
                return c.post('/api/hr/attendance/location-exemption/', {'staff_id': self.staff.pk, **data},
                              format='json')

        monday = at(2026, 12, 7, 10, 0)
        self.assertTrue(status_at(monday)['location_required'])
        # Staff can't exempt themselves.
        self.assertEqual(exempt(self.user, exempt=True).status_code, 403)
        r = exempt(self.director, exempt=True, until='2026-12-08', reason='Phone can\'t share location')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['location_exempt']['until'], '2026-12-08')
        st = status_at(monday)
        self.assertFalse(st['location_required'])
        self.assertTrue(st['tracking_exempt'])
        # Shown on the director's log.
        row = next(x for x in self._log(self.director, monday, date='2026-12-07').data['staff']
                   if x['staff_id'] == self.staff.pk)
        self.assertEqual(row['location_exempt']['reason'], "Phone can't share location")
        # Ends after its last day.
        self.assertTrue(status_at(at(2026, 12, 9, 10, 0))['location_required'])
        # Removed early.
        exempt(self.director, exempt=True)
        self.assertFalse(status_at(at(2026, 12, 9, 10, 0))['location_required'])
        exempt(self.director, exempt=False)
        self.assertTrue(status_at(monday)['location_required'])

    def test_location_events_carry_what_the_phone_reported(self):
        when = at(2026, 12, 7, 10, 0)
        with patch('hr.services.attendance_clock.timezone.now', return_value=when):
            post = lambda d: self.client.post('/api/hr/attendance/tracking-event/', d, format='json').data
            self.assertTrue(post({'event': 'location_retry', 'detail': 'Blocked for this site in the browser'})['recorded'])
            # Same event, different outcome: kept (it's a new attempt with a new result).
            self.assertTrue(post({'event': 'location_retry', 'detail': 'Blocked for Chrome in phone settings'})['recorded'])
            self.assertEqual(post({'event': 'location_retry', 'detail': 'Blocked for Chrome in phone settings'})['reason'], 'duplicate')
        r = self._log(self.director, at(2026, 12, 7, 11, 0), date='2026-12-07')
        row = next(s for s in r.data['staff'] if s['staff_id'] == self.staff.pk)
        self.assertEqual(
            [(e['event'], e['detail']) for e in row['events']],
            [('location_retry', 'Blocked for this site in the browser'),
             ('location_retry', 'Blocked for Chrome in phone settings')],
        )
        # Phoenix was open with no reading since 10:00, so that's a gap, but a
        # tap on the button is never given as its reason.
        [g] = row['gaps']
        self.assertEqual((g['from'], g['reason']), ('10:00', 'no_signal'))

    def test_gaps_are_labelled_with_what_happened(self):
        self._ping(at(2026, 12, 7, 9, 0), INSIDE)
        self._ping(at(2026, 12, 7, 9, 3), INSIDE)
        self._event(at(2026, 12, 7, 9, 4), 'backgrounded')
        self._event(at(2026, 12, 7, 9, 5), 'closed')
        self._ping(at(2026, 12, 7, 10, 0), INSIDE)
        self._ping(at(2026, 12, 7, 10, 3), INSIDE)
        # 10:03 → 11:00: nothing reported at all.
        r = self._log(self.director, at(2026, 12, 7, 11, 0), date='2026-12-07')
        row = next(s for s in r.data['staff'] if s['staff_id'] == self.staff.pk)
        g1, g2 = row['gaps']
        self.assertEqual((g1['from'], g1['to'], g1['reason'], g1['intentional']), ('09:03', '10:00', 'closed', True))
        self.assertIn('Closed Phoenix at 09:05', g1['label'])
        self.assertEqual((g2['from'], g2['reason'], g2['intentional'], g2['ongoing']), ('10:03', 'no_signal', False, True))
        self.assertEqual([e['event'] for e in row['events']], ['backgrounded', 'closed'])

    def test_time_blocked_before_the_first_reading_is_a_gap(self):
        # Opened Phoenix at 09:19 with location blocked; it only worked from 11:15.
        self._event(at(2026, 12, 7, 9, 19), 'location_blocked')
        self._event(at(2026, 12, 7, 9, 21), 'logged_out')
        self._event(at(2026, 12, 7, 11, 11), 'location_blocked')
        self._ping(at(2026, 12, 7, 11, 15), INSIDE)
        self._ping(at(2026, 12, 7, 11, 18), INSIDE)
        r = self._log(self.director, at(2026, 12, 7, 11, 20), date='2026-12-07')
        row = next(s for s in r.data['staff'] if s['staff_id'] == self.staff.pk)
        [g] = row['gaps']
        self.assertEqual((g['from'], g['to'], g['minutes'], g['ongoing']), ('09:19', '11:15', 116, False))
        self.assertEqual((g['reason'], g['intentional']), ('location_blocked', True))
        self.assertIn('Blocked location access at 11:11', g['label'])

    def test_blocked_all_day_with_no_reading_is_one_ongoing_gap(self):
        self._event(at(2026, 12, 7, 9, 0), 'location_blocked')
        r = self._log(self.director, at(2026, 12, 7, 10, 0), date='2026-12-07')
        row = next(s for s in r.data['staff'] if s['staff_id'] == self.staff.pk)
        [g] = row['gaps']
        self.assertEqual((g['from'], g['minutes'], g['ongoing'], g['reason']), ('09:00', 60, True, 'location_blocked'))

    def test_no_gap_after_clock_out(self):
        self._ping(at(2026, 12, 7, 9, 0), INSIDE)
        Attendance.objects.create(
            staff=self.staff, date=at(2026, 12, 7, 9, 0).date(), clock_in=time(9, 0), clock_out=time(9, 5),
            branch=self.branch, tenant=self.tenant,
        )
        r = self._log(self.director, at(2026, 12, 7, 15, 0), date='2026-12-07')
        row = next(s for s in r.data['staff'] if s['staff_id'] == self.staff.pk)
        self.assertEqual(row['gaps'], [])

    def test_location_required_for_staff_not_directors(self):
        with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 12, 7, 10, 0)):
            self.assertTrue(self.client.get(reverse('hr:attendance-my-status')).data['location_required'])
        with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 12, 7, 19, 0)):
            self.assertFalse(self.client.get(reverse('hr:attendance-my-status')).data['location_required'])
        Staff.objects.update_or_create(
            user=self.director,
            defaults=dict(first_name='Big', last_name='Boss', branch=self.branch, tenant=self.tenant,
                          owner=self.director),
        )
        c = APIClient()
        c.force_authenticate(self.director)
        with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 12, 7, 10, 0)):
            self.assertFalse(c.get(reverse('hr:attendance-my-status')).data['location_required'])
            self.assertTrue(c.get(reverse('hr:attendance-my-status')).data['tracking_exempt'])
        self.assertFalse(self.client.get(reverse('hr:attendance-my-status')).data['tracking_exempt'])

    # --- retention: detail for LOCATION_LOG_RETENTION_DAYS, then a summary per day ---

    def _old_day(self):
        self._ping(at(2026, 1, 5, 9, 0), INSIDE)
        self._ping(at(2026, 1, 5, 9, 3), INSIDE)
        self._ping(at(2026, 1, 5, 9, 6), FAR)
        self._event(at(2026, 1, 5, 9, 7), 'closed')
        self._ping(at(2026, 1, 5, 10, 0), INSIDE)
        self._ping(at(2026, 12, 7, 9, 0), INSIDE)   # recent: kept

    @override_settings(LOCATION_LOG_RETENTION_DAYS=183)
    def test_old_days_are_summarised_then_deleted(self):
        from datetime import date
        from hr.models import StaffLocationDaySummary, StaffLocationPing, StaffTrackingEvent
        from hr.services.location_tracking import purge_old_location_log
        self._old_day()

        stats = purge_old_location_log(today=date(2026, 12, 7), dry_run=True)
        self.assertEqual((stats['days'], stats['summaries'], stats['readings'], stats['events']), (1, 1, 4, 1))
        self.assertEqual(StaffLocationPing.objects.count(), 5)   # dry run deletes nothing

        purge_old_location_log(today=date(2026, 12, 7))
        self.assertEqual(list(StaffLocationPing.objects.values_list('date', flat=True)), [date(2026, 12, 7)])
        self.assertFalse(StaffTrackingEvent.objects.exists())
        s = StaffLocationDaySummary.objects.get(staff=self.staff, date=date(2026, 1, 5))
        self.assertEqual((s.readings_count, s.in_office_count, s.away_count), (4, 3, 1))
        self.assertEqual((str(s.first_seen), str(s.last_seen)), ('09:00:00', '10:00:00'))
        self.assertEqual(s.in_office_minutes, 6)
        # 09:06-10:00 after closing Phoenix (theirs), 10:00-17:30 no signal.
        self.assertEqual((s.gaps_count, s.gap_minutes, s.intentional_gaps_count), (2, 504, 1))
        self.assertEqual(s.events_count, 1)
        self.assertEqual(s.branch_id, self.branch.pk)

        # Running again changes nothing.
        purge_old_location_log(today=date(2026, 12, 7))
        self.assertEqual(StaffLocationDaySummary.objects.count(), 1)

    @override_settings(LOCATION_LOG_RETENTION_DAYS=183)
    def test_archived_day_shows_the_summary(self):
        from datetime import date
        from hr.services.location_tracking import purge_old_location_log
        self._old_day()
        purge_old_location_log(today=date(2026, 12, 7))
        r = self._log(self.director, at(2026, 12, 7, 12, 0), date='2026-01-05')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data['archived'])
        self.assertEqual(r.data['retention_days'], 183)
        row = next(s for s in r.data['staff'] if s['staff_id'] == self.staff.pk)
        self.assertEqual((row['readings_count'], row['first_seen'], row['last_seen']), (4, '09:00', '10:00'))
        self.assertEqual(row['readings'], [])
        self.assertEqual(row['summary']['intentional_gaps_count'], 1)
        # A recent day is still in full detail.
        r = self._log(self.director, at(2026, 12, 7, 12, 0), date='2026-12-07')
        self.assertFalse(r.data['archived'])
        row = next(s for s in r.data['staff'] if s['staff_id'] == self.staff.pk)
        self.assertEqual(len(row['readings']), 1)
