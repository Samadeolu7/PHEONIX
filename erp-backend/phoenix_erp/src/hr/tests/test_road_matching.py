"""Street routing for the Staff Location Map (hr/services/road_matching.py)."""
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from hr.services import road_matching

ROUTING = dict(
    LOCATION_ROUTING_ENABLED=True,
    LOCATION_ROUTING_BASE_URL='https://osrm.test',
    LOCATION_ROUTING_PROFILE='foot',
    LOCATION_ROUTING_TIMEOUT=1,
    LOCATION_ROUTING_LABEL='Test routing',
)


def line(count, lat=6.5, lng=3.3):
    """`count` points ~110 m apart heading east."""
    return [[lat, lng + index * 0.001] for index in range(count)]


def osrm_ok(points):
    """An OSRM Route answer: each point snapped 1e-5 north, one bend per leg."""
    waypoints = [{'location': [lng, lat + 0.00001]} for lat, lng in points]
    legs = []
    for (lat0, lng0), (lat1, lng1) in zip(points, points[1:]):
        mid = [(lng0 + lng1) / 2, lat0 + 0.0002]
        legs.append({'steps': [{'geometry': {'coordinates': [
            [lng0, lat0 + 0.00001], mid, [lng1, lat1 + 0.00001],
        ]}}]})
    response = Mock(status_code=200)
    response.json.return_value = {'code': 'Ok', 'waypoints': waypoints, 'routes': [{'legs': legs}]}
    return response


def answer(url, **kwargs):
    coords = url.rsplit('/', 1)[1].split(';')
    points = [[float(c.split(',')[1]), float(c.split(',')[0])] for c in coords]
    return osrm_ok(points)


@override_settings(**ROUTING)
class RouteChainsTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def route(self, *chains):
        parsed = road_matching.parse_chains(
            [{'id': str(i), 'points': pts} for i, pts in enumerate(chains)]
        )
        return road_matching.route_chains(parsed)

    def test_each_consecutive_pair_is_one_leg_from_snapped_point_to_snapped_point(self):
        with patch('hr.services.road_matching.requests.get', side_effect=answer) as get:
            [chain] = self.route(line(3))
        self.assertEqual(len(chain['legs']), 2)
        first, second = chain['legs']
        # Starts at the snapped first reading, follows the street, ends at the
        # snapped second reading; the next leg starts where this one ended.
        self.assertEqual(first[0], [6.50001, 3.3])
        self.assertEqual(first[-1], [6.50001, 3.301])
        self.assertEqual(len(first), 3)
        self.assertEqual(second[0], first[-1])
        url = get.call_args[0][0]
        self.assertIn('/route/v1/foot/', url)

    def test_long_chains_are_split_without_losing_a_leg(self):
        with patch('hr.services.road_matching.requests.get', side_effect=answer) as get:
            [chain] = self.route(line(120))
        self.assertEqual(len(chain['legs']), 119)
        self.assertTrue(all(leg for leg in chain['legs']))
        self.assertEqual(get.call_count, 3)  # 50 + 50 + 22 waypoints, overlapping by one

    def test_a_failed_chunk_only_loses_its_own_legs(self):
        calls = {'n': 0}

        def flaky(url, **kwargs):
            calls['n'] += 1
            if calls['n'] == 2:
                raise road_matching.requests.ConnectionError('offline')
            return answer(url)

        with patch('hr.services.road_matching.requests.get', side_effect=flaky):
            [chain] = self.route(line(120))
        legs = chain['legs']
        self.assertTrue(all(legs[:49]))
        self.assertTrue(all(leg is None for leg in legs[49:98]))
        self.assertTrue(all(legs[98:]))

    def test_no_route_gives_none_legs_and_is_not_retried_immediately(self):
        response = Mock(status_code=200)
        response.json.return_value = {'code': 'NoRoute'}
        with patch('hr.services.road_matching.requests.get', return_value=response) as get:
            self.assertEqual(self.route(line(3))[0]['legs'], [None, None])
            self.assertEqual(self.route(line(3))[0]['legs'], [None, None])
        self.assertEqual(get.call_count, 1)

    def test_identical_chains_are_routed_once(self):
        with patch('hr.services.road_matching.requests.get', side_effect=answer) as get:
            first = self.route(line(4))
            second = self.route(line(4))
        self.assertEqual(first, second)
        self.assertEqual(get.call_count, 1)

    def test_two_readings_on_the_same_street_point_still_make_a_leg(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            'code': 'Ok',
            'waypoints': [{'location': [3.3, 6.5]}, {'location': [3.3, 6.5]}],
            'routes': [{'legs': [{'steps': []}]}],
        }
        with patch('hr.services.road_matching.requests.get', return_value=response):
            [chain] = self.route([[6.5, 3.3], [6.50001, 3.3]])
        self.assertEqual(chain['legs'], [[[6.5, 3.3], [6.5, 3.3]]])

    @override_settings(LOCATION_ROUTING_ENABLED=False)
    def test_disabled_makes_no_requests(self):
        with patch('hr.services.road_matching.requests.get') as get:
            self.assertEqual(self.route(line(3))[0]['legs'], [None, None])
        get.assert_not_called()

    def test_provider_name_and_enabled_flags(self):
        self.assertTrue(road_matching.enabled())
        self.assertEqual(road_matching.provider_name(), 'Test routing')
        with override_settings(LOCATION_ROUTING_ENABLED=False):
            self.assertFalse(road_matching.enabled())


class ParseChainsTests(SimpleTestCase):
    def test_rejects_malformed_or_oversized_input(self):
        bad = [
            'nope',
            [{'id': 'a', 'points': [[6.5, 3.3]]}],  # one point is not a leg
            [{'id': 'a', 'points': [[6.5, 3.3], ['x', 3.3]]}],
            [{'id': 'a', 'points': [[95, 3.3], [6.5, 3.3]]}],
            [{'id': 'a', 'points': [[float('nan'), 3.3], [6.5, 3.3]]}],
            [{'id': 'a', 'points': line(road_matching.MAX_POINTS_PER_CHAIN + 1)}],
        ]
        for raw in bad:
            with self.assertRaises(road_matching.InvalidChains, msg=repr(raw)[:80]):
                road_matching.parse_chains(raw)

    def test_accepts_numbers_and_numeric_strings(self):
        self.assertEqual(
            road_matching.parse_chains([{'id': 7, 'points': [['6.5', '3.3'], [6.6, 3.4]]}]),
            [('7', [(6.5, 3.3), (6.6, 3.4)])],
        )
