"""Street routing for the Staff Location Map (hr/services/road_matching.py)."""
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from hr.services import road_matching

ROUTING = dict(
    LOCATION_ROUTING_ENABLED=True,
    LOCATION_ROUTING_BASE_URL='https://osrm.test',
    LOCATION_ROUTING_PROFILE='driving',
    LOCATION_ROUTING_TIMEOUT=1,
    LOCATION_ROUTING_LABEL='Test routing',
)


def reading(lat, lng, time, accuracy=10):
    return {'lat': lat, 'lng': lng, 'time': time, 'accuracy': accuracy}


def moving_run(start_hour=9, count=5, lat=6.500000, lng=3.300000):
    """Points ~110 m apart heading east, two minutes apart."""
    return [
        reading(lat, lng + index * 0.001, f'{start_hour:02d}:{index * 2:02d}')
        for index in range(count)
    ]


def osrm_response(coordinates):
    response = Mock(status_code=200)
    response.json.return_value = {
        'code': 'Ok',
        'tracepoints': [{'matchings_index': 0} for _ in range(5)],
        'matchings': [{'geometry': {'coordinates': coordinates}}],
    }
    return response


@override_settings(**ROUTING)
class RoadMatchingTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_office_jitter_is_not_routed(self):
        # Centimeters apart: someone sitting in the office, not a journey.
        readings = [
            reading(6.5 + index * 0.00002, 3.3, f'09:0{index}') for index in range(5)
        ]
        with patch('hr.services.road_matching.requests.get') as get:
            self.assertEqual(road_matching.road_paths_for_staff(readings), [])
        get.assert_not_called()

    def test_noisy_office_fixes_still_do_not_look_like_a_journey(self):
        # A desk phone jumps back and forth tens of metres, so the distance
        # between fixes adds up over the day, but it never gets far from where
        # it started. That is noise, not travel, so nothing is routed.
        readings = [
            reading(
                6.5000 + (0.0004 if index % 2 else 0),
                3.3 + (0.0004 if index % 3 else 0),
                f'09:{index:02d}',
            )
            for index in range(10)
        ]
        with patch('hr.services.road_matching.requests.get') as get:
            self.assertEqual(road_matching.road_paths_for_staff(readings), [])
        get.assert_not_called()

    def test_moving_run_is_routed_and_geometry_is_lat_lng(self):
        response = osrm_response([[3.3, 6.5], [3.301, 6.501], [3.305, 6.505]])
        with patch('hr.services.road_matching.requests.get', return_value=response) as get:
            runs = road_matching.road_paths_for_staff(moving_run())
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]['points'], [[6.5, 3.3], [6.501, 3.301], [6.505, 3.305]])
        # The times let the map match the street path to the right stretch of
        # the day; 09:00 is the first reading and 09:08 the last of five.
        self.assertEqual(runs[0]['start'], '09:00')
        self.assertEqual(runs[0]['end'], '09:08')
        self.assertEqual(get.call_count, 1)

    def test_long_silence_splits_the_day_into_separate_routes(self):
        response = osrm_response([[3.3, 6.5], [3.304, 6.504]])
        readings = moving_run(start_hour=9) + moving_run(
            start_hour=11, lat=6.52, lng=3.36
        )
        with patch('hr.services.road_matching.requests.get', return_value=response) as get:
            runs = road_matching.road_paths_for_staff(readings)
        self.assertEqual(len(runs), 2)
        self.assertEqual([run['start'] for run in runs], ['09:00', '11:00'])
        self.assertEqual(get.call_count, 2)

    def test_identical_coordinates_are_routed_once(self):
        # The same journey twice is one route request; the cached geometry is
        # reused, so opening the map repeatedly stays light on the server.
        response = osrm_response([[3.3, 6.5], [3.304, 6.504]])
        with patch('hr.services.road_matching.requests.get', return_value=response) as get:
            first = road_matching.road_paths_for_staff(moving_run())
            second = road_matching.road_paths_for_staff(moving_run())
        self.assertEqual(first, second)
        self.assertEqual(get.call_count, 1)

    def test_failed_route_falls_back_and_is_not_retried_immediately(self):
        response = Mock(status_code=200)
        response.json.return_value = {'code': 'NoRoute'}
        with patch('hr.services.road_matching.requests.get', return_value=response) as get:
            self.assertEqual(road_matching.road_paths_for_staff(moving_run()), [])
            self.assertEqual(get.call_count, 1)
            # The failure is remembered briefly instead of hammering the server.
            self.assertEqual(road_matching.road_paths_for_staff(moving_run()), [])
            self.assertEqual(get.call_count, 1)

    def test_http_or_connection_errors_are_swallowed(self):
        with patch(
            'hr.services.road_matching.requests.get',
            side_effect=road_matching.requests.ConnectionError('offline'),
        ):
            self.assertEqual(road_matching.road_paths_for_staff(moving_run()), [])

    @override_settings(LOCATION_ROUTING_ENABLED=False)
    def test_disabled_makes_no_requests(self):
        with patch('hr.services.road_matching.requests.get') as get:
            self.assertEqual(road_matching.road_paths_for_staff(moving_run()), [])
        get.assert_not_called()

    def test_unusable_readings_are_ignored(self):
        readings = [
            {'lat': 'nope', 'lng': '3.3', 'time': '09:00'},
            {'lat': 95, 'lng': 3.3, 'time': '09:02'},
            {'lat': 6.5, 'lng': 3.3, 'time': 'not-a-time'},
        ]
        self.assertEqual(road_matching.road_paths_for_staff(readings), [])

    def test_bad_accuracy_is_not_routed_through(self):
        # The only moving fixes are wildly inaccurate; the steady one is not a
        # journey, so there is nothing safe to route.
        readings = [
            reading(6.5, 3.3, '09:00', accuracy=10),
            reading(6.6, 3.4, '09:02', accuracy=5000),
            reading(6.5, 3.3, '09:04', accuracy=10),
        ]
        with patch('hr.services.road_matching.requests.get') as get:
            self.assertEqual(road_matching.road_paths_for_staff(readings), [])
        get.assert_not_called()

    def test_provider_name_and_enabled_flags(self):
        self.assertTrue(road_matching.enabled())
        self.assertEqual(road_matching.provider_name(), 'Test routing')
        with override_settings(LOCATION_ROUTING_ENABLED=False):
            self.assertFalse(road_matching.enabled())
