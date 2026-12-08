"""
Snap a staff member's GPS readings to the street network.

The Staff Location Map normally joins readings with an interpolated curve,
which is honest but cuts across buildings and blocks. This module asks an
OSRM server to route through the readings instead, so the drawn trail follows
actual streets. OSRM snaps each waypoint to the nearest road itself.

Two details keep the result usable:

* Stationary jitter (someone sitting in the office) is not routed at all —
  only runs whose readings spread beyond a small radius are journeys.
* Readings are simplified (Douglas–Peucker) before routing, and every actual
  reading is still shown as a dot on the map. Routing through every noisy fix
  makes the line zigzag from one parallel street to the next; routing through
  the shape of the movement keeps it on one road.

The public OpenStreetMap demo server is used by default so this needs no key,
but it is meant for light use. Route geometry is cached per chunk of
coordinates, so a day is routed once no matter how many people open the map.
Every failure is soft: the caller gets no road path and the map falls back to
its fitted curve. Point LOCATION_ROUTING_BASE_URL at a self-hosted OSRM to
keep staff coordinates in-house.
"""
from __future__ import annotations

import hashlib
import logging
import math

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = 'https://router.project-osrm.org'
# A run whose readings never get this far from the first one is jitter
# around one place, not a journey, and is not routed.
MIN_RUN_METERS = 150
# Simplify away readings this close to the line between their neighbours:
# GPS noise would otherwise make the route hop between parallel streets.
SIMPLIFY_METERS = 50
# A reading this inaccurate is not trusted as a routing waypoint (it is still
# drawn as a dot). Readings with no accuracy reported are kept.
MAX_ACCURACY_METERS = 200
# The demo server accepts well over 80 waypoints; stay comfortably below.
MAX_WAYPOINTS = 60
# Split a run into separate trails after this silence, as the location log does.
GAP_MINUTES = 10
# Cap the work per person per day, however patchy their readings are.
MAX_RUNS_PER_STAFF = 3
MAX_ROUTE_ATTEMPTS = 12
CACHE_SECONDS = 6 * 60 * 60
FAILURE_CACHE_SECONDS = 5 * 60


def _setting(name, default):
    return getattr(settings, name, default)


def enabled() -> bool:
    """Whether street routing is switched on for this deployment."""
    return bool(_setting('LOCATION_ROUTING_ENABLED', True))


def provider_name() -> str:
    """A short label for the routing source ('OpenStreetMap routing')."""
    return _setting('LOCATION_ROUTING_LABEL', 'OpenStreetMap routing')


def _haversine_meters(a, b) -> float:
    lat1, lng1 = a
    lat2, lng2 = b
    radius = 6_371_000
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    h = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lng / 2) ** 2
    )
    return 2 * radius * math.asin(min(1.0, math.sqrt(h)))


def _parse_minutes(label) -> int | None:
    try:
        hours, minutes = str(label or '').split(':')[:2]
        hours, minutes = int(hours), int(minutes)
    except (TypeError, ValueError):
        return None
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        return None
    return hours * 60 + minutes


def _clean(readings):
    """Drop readings that cannot be used as a routing waypoint."""
    points = []
    for reading in readings or []:
        try:
            lat = float(reading.get('lat'))
            lng = float(reading.get('lng'))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lng)):
            continue
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            continue
        minutes = _parse_minutes(reading.get('time'))
        if minutes is None:
            continue
        accuracy = reading.get('accuracy')
        if accuracy is not None:
            try:
                accuracy = float(accuracy)
            except (TypeError, ValueError):
                accuracy = None
        if accuracy is not None and accuracy > MAX_ACCURACY_METERS:
            continue
        points.append({'lat': lat, 'lng': lng, 'minutes': minutes})
    points.sort(key=lambda p: p['minutes'])
    return points


def _split_runs(points):
    """Split a day at silences longer than GAP_MINUTES."""
    runs = []
    run = []
    previous = None
    for point in points:
        if run and previous is not None and point['minutes'] - previous > GAP_MINUTES:
            runs.append(run)
            run = []
        run.append(point)
        previous = point['minutes']
    if run:
        runs.append(run)
    return runs


def _run_spread_meters(run) -> float:
    """How far the run got from where it started.

    Not the same as the length walked between readings: a phone sitting on a
    desk reports a jump of tens of metres every few minutes, and the sum of
    those jumps looks like kilometres by the end of the day. The spread stays
    small for someone who never left one place, however noisy their fixes.
    """
    origin = (run[0]['lat'], run[0]['lng'])
    return max(
        _haversine_meters(origin, (point['lat'], point['lng'])) for point in run
    )


def _local_xy(point, origin):
    lat, lng = point
    metres_per_lng = 111_320 * max(0.1, math.cos(math.radians(origin[0])))
    return ((lng - origin[1]) * metres_per_lng, (lat - origin[0]) * 110_540)


def _simplify(points, tolerance):
    """Douglas–Peucker: keep the shape, drop the GPS jitter.

    `points` are (lat, lng) tuples. Start and end are always kept.
    """
    if len(points) < 3:
        return list(points)
    xy = [_local_xy(point, points[0]) for point in points]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last <= first + 1:
            continue
        ax, ay = xy[first]
        bx, by = xy[last]
        dx, dy = bx - ax, by - ay
        span = math.hypot(dx, dy)
        farthest, farthest_distance = -1, -1.0
        for index in range(first + 1, last):
            px, py = xy[index]
            if span == 0:
                distance = math.hypot(px - ax, py - ay)
            else:
                distance = abs(dy * (px - ax) - dx * (py - ay)) / span
            if distance > farthest_distance:
                farthest, farthest_distance = index, distance
        if farthest_distance > tolerance:
            keep[farthest] = True
            stack.append((first, farthest))
            stack.append((farthest, last))
    return [point for point, kept in zip(points, keep) if kept]


def _cache_get(key):
    try:
        return cache.get(key)
    except Exception:  # cache is best-effort; never fail the map for it
        return None


def _cache_set(key, value, seconds):
    try:
        cache.set(key, value, seconds)
    except Exception:
        pass


def _route_chunk(anchors):
    """Route through `anchors` [(lat, lng), ...]; [lat, lng] path or None."""
    base = str(_setting('LOCATION_ROUTING_BASE_URL', DEFAULT_BASE_URL)).rstrip('/')
    profile = str(_setting('LOCATION_ROUTING_PROFILE', 'driving'))
    timeout = float(_setting('LOCATION_ROUTING_TIMEOUT', 6))
    coordinates = ';'.join(f'{lat:.6f},{lng:.6f}' for lat, lng in anchors)
    url = f'{base}/route/v1/{profile}/{coordinates}'
    key = 'loc-road:' + hashlib.sha1(f'{url}|geojson'.encode()).hexdigest()

    cached = _cache_get(key)
    if cached is not None:
        return cached or None  # [] remembers a failure

    try:
        response = requests.get(
            url,
            params={
                'geometries': 'geojson',
                'overview': 'full',
                # Don't invent a U-turn at every waypoint.
                'continue_straight': 'true',
            },
            timeout=timeout,
            headers={'User-Agent': 'PhoenixERP-location-map'},
        )
    except requests.RequestException as exc:
        logger.debug('OSRM route request failed: %s', exc)
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None

    if response.status_code != 200:
        logger.debug('OSRM route returned HTTP %s', response.status_code)
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None
    try:
        data = response.json()
    except ValueError:
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None

    if data.get('code') != 'Ok':
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None
    routes = data.get('routes') or []
    coordinates_out = (
        (routes[0].get('geometry') or {}).get('coordinates') if routes else None
    ) or []
    path = []
    for pair in coordinates_out:
        try:
            lng, lat = float(pair[0]), float(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.isfinite(lat) and math.isfinite(lng):
            path.append([round(lat, 6), round(lng, 6)])
    if len(path) < 2:
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None

    _cache_set(key, path, CACHE_SECONDS)
    return path


def _route_span(anchors, budget):
    """Route a whole span, splitting it when a waypoint cannot be snapped.

    OSRM fails the entire request if a single waypoint is too far from a road
    (e.g. a reading deep inside a building). Splitting halves the damage to a
    short stretch instead of losing the person's whole trail.
    """
    if len(anchors) < 2 or budget[0] <= 0:
        return []
    if len(anchors) <= MAX_WAYPOINTS:
        budget[0] -= 1
        path = _route_chunk(anchors)
        if path:
            return [path]
        if len(anchors) <= 3:
            return []
        middle = len(anchors) // 2
        return _route_span(anchors[: middle + 1], budget) + _route_span(
            anchors[middle:], budget
        )
    step = MAX_WAYPOINTS - 1
    paths = []
    for start in range(0, len(anchors) - 1, step):
        paths.extend(_route_span(anchors[start : start + MAX_WAYPOINTS], budget))
    return paths


def _format_minutes(minutes: int) -> str:
    """Minutes since midnight -> "HH:MM" (the label readings carry)."""
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def road_paths_for_staff(readings):
    """Street paths for one person's day.

    `readings` are dicts with lat, lng, time ("HH:MM") and optional accuracy.
    Returns a list of runs, each {'start': "HH:MM", 'end': "HH:MM",
    'points': [[lat, lng], ...]}. The times say which readings the path was
    routed between, so the map can draw a street path for that stretch and
    keep its fitted curve for the parts routing could not match. An empty
    list means there is nothing worth routing (or routing is unavailable),
    and the map should keep its curve everywhere.
    """
    if not enabled():
        return []
    points = _clean(readings)
    if len(points) < 2:
        return []
    routed = []
    budget = [MAX_ROUTE_ATTEMPTS]
    # Route the journeys that cover the most ground first; a day with many
    # short hops should not spend its allowance on the least useful ones.
    journeys = [
        (spread, run)
        for run in _split_runs(points)
        if (spread := _run_spread_meters(run)) >= MIN_RUN_METERS
    ]
    journeys.sort(key=lambda item: item[0], reverse=True)
    for _, run in journeys[:MAX_RUNS_PER_STAFF]:
        anchors = _simplify([(p['lat'], p['lng']) for p in run], SIMPLIFY_METERS)
        if len(anchors) < 2:
            continue
        for path in _route_span(anchors, budget):
            routed.append({
                'start': _format_minutes(run[0]['minutes']),
                'end': _format_minutes(run[-1]['minutes']),
                'points': path,
            })
        if budget[0] <= 0:
            break
    return routed
