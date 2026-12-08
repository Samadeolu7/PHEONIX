"""
Snap a staff member's GPS readings to the street network.

The Staff Location Map normally joins readings with an interpolated curve,
which can cut across buildings and blocks. This module asks an explicitly
configured OSRM server to map-match the GPS trace, using timestamps and GPS
accuracy to choose likely roads.

Two details keep the result usable:

* Stationary jitter (someone sitting in the office) is not routed at all —
  only runs whose readings spread beyond a small radius are journeys.
* Map matching uses the original readings and their reported accuracy. A run
  is used only when OSRM matches it completely; otherwise the map keeps its
  fitted curve instead of showing a partial line as if it were complete.

Routing is off unless an administrator enables it and configures a server.
Matched geometry is cached per chunk. Every failure is soft: the caller gets
no road path and the map falls back to its fitted curve.
"""
from __future__ import annotations

import hashlib
import logging
import math
import time

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = ''
# A run whose readings never get this far from the first one is jitter
# around one place, not a journey, and is not routed.
MIN_RUN_METERS = 150
# A reading this inaccurate is not trusted as a routing waypoint (it is still
# drawn as a dot). Readings with no accuracy reported are kept.
MAX_ACCURACY_METERS = 200
# OSRM's default GPS radius is only 5 m. Use a more realistic fallback when
# the device did not report accuracy.
DEFAULT_ACCURACY_METERS = 50
# Stay below common OSRM Match service coordinate limits.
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
    return bool(_setting('LOCATION_ROUTING_ENABLED', False)) and bool(
        str(_setting('LOCATION_ROUTING_BASE_URL', DEFAULT_BASE_URL)).strip()
    )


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
        try:
            timestamp = int(reading.get('timestamp'))
        except (TypeError, ValueError):
            timestamp = minutes * 60
        accuracy = reading.get('accuracy')
        if accuracy is not None:
            try:
                accuracy = float(accuracy)
            except (TypeError, ValueError):
                accuracy = None
        if accuracy is not None and accuracy > MAX_ACCURACY_METERS:
            continue
        if accuracy is None or not math.isfinite(accuracy) or accuracy <= 0:
            accuracy = DEFAULT_ACCURACY_METERS
        points.append({
            'lat': lat,
            'lng': lng,
            'minutes': minutes,
            'timestamp': timestamp,
            'accuracy': accuracy,
        })
    points.sort(key=lambda p: p['timestamp'])
    return points


def _split_runs(points):
    """Split a day at silences longer than GAP_MINUTES."""
    runs = []
    run = []
    previous = None
    for point in points:
        if run and previous is not None and point['timestamp'] - previous > GAP_MINUTES * 60:
            runs.append(run)
            run = []
        run.append(point)
        previous = point['timestamp']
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


def _match_chunk(points, budget, deadline=None):
    """Map-match one chunk of GPS points; return a complete [lat, lng] path."""
    if budget[0] <= 0 or (deadline is not None and time.monotonic() >= deadline):
        return None
    base = str(_setting('LOCATION_ROUTING_BASE_URL', DEFAULT_BASE_URL)).strip().rstrip('/')
    if not base:
        return None
    profile = str(_setting('LOCATION_ROUTING_PROFILE', 'driving'))
    timeout = float(_setting('LOCATION_ROUTING_TIMEOUT', 6))
    coordinates = ';'.join(f"{point['lng']:.6f},{point['lat']:.6f}" for point in points)
    timestamps = ';'.join(str(point['timestamp']) for point in points)
    radiuses = ';'.join(f"{point['accuracy']:.1f}" for point in points)
    url = f'{base}/match/v1/{profile}/{coordinates}'
    params = {
        'geometries': 'geojson',
        'overview': 'full',
        'timestamps': timestamps,
        'radiuses': radiuses,
        # Location pings are normally a couple of minutes apart. The run has
        # already been split at real silences, so OSRM must not split at 60s.
        'gaps': 'ignore',
    }
    key = 'loc-road:' + hashlib.sha1(f'{url}|{sorted(params.items())}'.encode()).hexdigest()

    cached = _cache_get(key)
    if cached is not None:
        return cached or None  # [] remembers a failure

    remaining = timeout
    if deadline is not None:
        remaining = min(remaining, deadline - time.monotonic())
        if remaining <= 0:
            return None
    budget[0] -= 1
    try:
        response = requests.get(
            url,
            params=params,
            timeout=remaining,
            headers={'User-Agent': 'PhoenixERP-location-map'},
        )
    except requests.RequestException as exc:
        logger.debug('OSRM map-match request failed: %s', exc)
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

    if not isinstance(data, dict) or data.get('code') != 'Ok':
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None
    tracepoints = data.get('tracepoints') or []
    matchings = data.get('matchings') or []
    # If OSRM split or rejected any part, keep the whole fitted curve. A
    # partial road line must not silently replace the entire GPS segment.
    if len(tracepoints) != len(points) or len(matchings) != 1 or not isinstance(matchings[0], dict):
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None
    if any(not isinstance(item, dict) or item.get('matchings_index') != 0 for item in tracepoints):
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None
    geometry = matchings[0].get('geometry') or {}
    coordinates_out = geometry.get('coordinates') if isinstance(geometry, dict) else None
    coordinates_out = coordinates_out if isinstance(coordinates_out, list) else []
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


def _format_minutes(minutes: int) -> str:
    """Minutes since midnight -> "HH:MM" (the label readings carry)."""
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def road_paths_for_staff(readings, *, deadline=None):
    """Street paths for one person's day.

    `readings` are dicts with lat, lng, time ("HH:MM"), timestamp and
    optional accuracy.
    Returns a list of runs, each {'start': "HH:MM", 'end': "HH:MM",
    'points': [[lat, lng], ...]}. A run is returned only when its complete
    trace was matched. Otherwise the map should keep its fitted curve.
    """
    if not enabled():
        return []
    points = _clean(readings)
    if len(points) < 2:
        return []
    routed = []
    budget = [MAX_ROUTE_ATTEMPTS]
    # Match the journeys that cover the most ground first; a day with many
    # short hops should not spend its allowance on the least useful ones.
    journeys = [
        (spread, run)
        for run in _split_runs(points)
        if (spread := _run_spread_meters(run)) >= MIN_RUN_METERS
    ]
    journeys.sort(key=lambda item: item[0], reverse=True)
    for _, run in journeys[:MAX_RUNS_PER_STAFF]:
        if deadline is not None and time.monotonic() >= deadline:
            break
        if len(run) < 2:
            continue
        chunks = []
        step = MAX_WAYPOINTS - 1
        for start in range(0, len(run) - 1, step):
            chunk = run[start : start + MAX_WAYPOINTS]
            if len(chunk) < 2:
                continue
            path = _match_chunk(chunk, budget, deadline)
            if not path:
                chunks = []
                break
            chunks.append(path)
        if chunks:
            # Chunks overlap by one sample. Drop their duplicated join point.
            path = list(chunks[0])
            for chunk in chunks[1:]:
                path.extend(chunk[1:])
            routed.append({
                'start': _format_minutes(run[0]['minutes']),
                'end': _format_minutes(run[-1]['minutes']),
                'points': path,
            })
        if budget[0] <= 0 or (deadline is not None and time.monotonic() >= deadline):
            break
    return routed
