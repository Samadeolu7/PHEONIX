"""Weak-GPS clock-in proposals: an hour of 'probably at work' readings, reviewed at end of day."""
from datetime import time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from branches.models import Branch
from hr.models import Attendance, Staff, WeakGpsClockIn
from hr.tests.test_clock_in_out import at
from users.models import Tenant

User = get_user_model()

OFFICE = (Decimal('6.524400'), Decimal('3.379200'))
NEAR = {'latitude': 6.5280, 'longitude': 3.3792}      # ~400 m: outside the 100 m radius
AWAY = {'latitude': 6.6000, 'longitude': 3.3792}      # ~8.4 km


@override_settings(
    ATTENDANCE_TIME_ZONE='Africa/Lagos', OFFICE_HOURS_START='08:30', OFFICE_HOURS_END='17:30',
    WEAK_GPS_MIN_MINUTES=60,
)
class WeakGpsTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Weak Co')
        self.branch = Branch.objects.create(
            name='Head Office', code='WG1', tenant=self.tenant,
            latitude=OFFICE[0], longitude=OFFICE[1], attendance_radius_meters=100,
        )
        self.user = User.objects.create_user(
            username='weak', email='weak@x.com', password='pw12345678', tenant=self.tenant, branch=self.branch,
        )
        self.staff, _ = Staff.objects.update_or_create(
            user=self.user,
            defaults=dict(first_name='Ada', last_name='Weak', department='Ops', position='Teller',
                          branch=self.branch, tenant=self.tenant, owner=self.user),
        )
        self.director = User.objects.create_user(
            username='dir', email='dir@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_system_admin=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _ping(self, when, pos, accuracy):
        with patch('hr.services.attendance_clock.timezone.now', return_value=when):
            return self.client.post(
                '/api/hr/attendance/location-ping/', {**pos, 'accuracy': accuracy}, format='json',
            ).data

    def _readings(self, start, minutes, pos=NEAR, accuracy=800):
        t = start
        while t <= start + timedelta(minutes=minutes):
            r = self._ping(t, pos, accuracy)
            assert r['recorded'], r
            t += timedelta(minutes=3)

    def _proposal(self):
        return WeakGpsClockIn.objects.filter(staff=self.staff).first()

    def _review(self, user, pid, decision, when=None):
        c = APIClient()
        c.force_authenticate(user)
        with patch('hr.services.attendance_clock.timezone.now', return_value=when or at(2026, 12, 7, 17, 45)):
            return c.post('/api/hr/attendance/weak-gps-review/', {'id': pid, 'decision': decision}, format='json')

    def test_an_hour_of_weak_readings_proposes_a_clock_in_at_the_first(self):
        self._readings(at(2026, 12, 7, 8, 40), 54)          # 08:40–09:34: not an hour yet
        self.assertIsNone(self._proposal())
        self._readings(at(2026, 12, 7, 9, 37), 6)            # reaches 09:43
        p = self._proposal()
        self.assertIsNotNone(p)
        self.assertEqual(p.proposed_clock_in, time(8, 40))
        self.assertEqual(p.status, 'pending')
        self.assertGreaterEqual(p.minutes, 60)
        # Nothing changes until it's reviewed.
        self.assertFalse(Attendance.objects.filter(staff=self.staff).exists())

    def test_a_clearly_away_reading_breaks_the_run(self):
        self._readings(at(2026, 12, 7, 8, 40), 30)
        self._ping(at(2026, 12, 7, 9, 13), AWAY, 20)
        self._readings(at(2026, 12, 7, 9, 16), 45)           # 09:16–10:01 alone: 45 min
        self.assertIsNone(self._proposal())

    def test_too_vague_to_say_anything_does_not_count(self):
        far_vague = {'latitude': 6.5400, 'longitude': 3.3792}   # ~1.7 km, ±2 km
        self._readings(at(2026, 12, 7, 8, 40), 70, pos=far_vague, accuracy=2000)
        self.assertIsNone(self._proposal())

    def test_already_clocked_in_earlier_means_no_proposal(self):
        Attendance.objects.create(staff=self.staff, date=at(2026, 12, 7, 8, 0).date(), clock_in=time(8, 35),
                                  branch=self.branch, tenant=self.tenant)
        self._readings(at(2026, 12, 7, 8, 40), 63)
        self.assertIsNone(self._proposal())

    def test_approve_clocks_in_or_moves_a_later_clock_in_earlier(self):
        Attendance.objects.create(staff=self.staff, date=at(2026, 12, 7, 8, 0).date(), clock_in=time(10, 5),
                                  branch=self.branch, tenant=self.tenant)
        self._readings(at(2026, 12, 7, 8, 40), 63)
        p = self._proposal()
        # Staff can't review (their own or anyone's).
        self.assertEqual(self._review(self.user, p.pk, 'approve').status_code, 403)
        r = self._review(self.director, p.pk, 'approve')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['status'], 'approved')
        att = Attendance.objects.get(staff=self.staff)
        self.assertEqual(att.clock_in, time(8, 40))
        self.assertIn('weak GPS', att.notes)
        # Reviewed once only.
        self.assertEqual(self._review(self.director, p.pk, 'reject').status_code, 409)

    def test_approve_with_no_attendance_creates_it(self):
        self._readings(at(2026, 12, 7, 8, 40), 63)
        self._review(self.director, self._proposal().pk, 'approve')
        att = Attendance.objects.get(staff=self.staff)
        self.assertEqual((att.clock_in, att.status, att.branch_id), (time(8, 40), 'present', self.branch.pk))

    def test_reject_changes_nothing(self):
        self._readings(at(2026, 12, 7, 8, 40), 63)
        r = self._review(self.director, self._proposal().pk, 'reject')
        self.assertEqual(r.data['status'], 'rejected')
        self.assertFalse(Attendance.objects.filter(staff=self.staff).exists())

    def test_list_and_end_of_day_notice(self):
        from notifications.models import Notification, NotificationChannel
        from hr.services.weak_gps import end_of_day
        NotificationChannel.objects.get_or_create(code='in_app', defaults={'name': 'In-app'})
        self._readings(at(2026, 12, 7, 8, 40), 63)
        c = APIClient()
        c.force_authenticate(self.director)
        with patch('hr.services.attendance_clock.timezone.now', return_value=at(2026, 12, 7, 17, 45)):
            r = c.get('/api/hr/attendance/weak-gps/', {'date': '2026-12-07', 'status': 'pending'})
            [row] = r.data['items']
            self.assertEqual((row['name'], row['proposed_clock_in'], row['current_clock_in']), ('Ada Weak', '08:40', None))
            self.assertEqual(end_of_day(at(2026, 12, 7, 17, 45).date()), 1)
        n = Notification.objects.get(recipient_user=self.director)
        self.assertIn('1 weak-GPS clock-in to review', n.subject)
        self.assertIn('Ada Weak (08:40)', n.message)
        self.assertFalse(Notification.objects.filter(recipient_user=self.user).exists())

    def test_typical_position_must_be_near_the_office(self):
        # ~900 m away with a 1 km uncertainty: the office is "possible" every
        # time, but the readings sit well away from it.
        drift = {'latitude': 6.5325, 'longitude': 3.3792}
        self._readings(at(2026, 12, 7, 8, 40), 63, pos=drift, accuracy=1000)
        self.assertIsNone(self._proposal())

    def test_a_reviewed_proposal_is_never_changed(self):
        self._readings(at(2026, 12, 7, 8, 40), 63)
        p = self._proposal()
        self._review(self.director, p.pk, 'reject')
        self._readings(at(2026, 12, 7, 11, 0), 63)
        p.refresh_from_db()
        self.assertEqual((p.status, p.proposed_clock_in), ('rejected', time(8, 40)))
