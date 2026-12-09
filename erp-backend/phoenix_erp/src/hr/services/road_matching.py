"""Route each timed location reading to the next along the street network.

OSRM's Route service snaps each supplied waypoint to a routable street and
finds the shortest route through the waypoints in their supplied order.
Routing is opt-in, cached per chunk, and best-effort when the server is down.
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
MAX_WAYPOINTS = 50
MAX_ROUTE_ATTEMPTS = 12
CACHE_SECONDS = 6 * 60 * 60
FAILURE_CACHE_SECONDS = 5 * 60


def _setting(name, default):
    return getattr(settings, name, default)


def enabled() -> bool:
    """Whether street routing is enabled and has a configured OSRM server."""
    return bool(_setting('LOCATION_ROUTING_ENABLED', False)) and bool(
        str(_setting('LOCATION_ROUTING_BASE_URL', DEFAULT_BASE_URL)).strip()
    )


def provider_name() -> str:
    return _setting('LOCATION_ROUTING_LABEL', 'OpenStreetMap routing')


def _parse_minutes(label):
    try:
        hours, minutes = str(label or '').split(':')[:2]
        hours, minutes = int(hours), int(minutes)
    except (TypeError, ValueError):
        return None
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        return None
    return hours * 60 + minutes


def _clean(readings):
    """Keep all valid readings and order them by their original timestamp."""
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
        points.append({
            'lat': lat,
            'lng': lng,
            'minutes': minutes,
            'timestamp': timestamp,
        })
    points.sort(key=lambda point: point['timestamp'])
    return points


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


def _route_chunk(points, budget, deadline=None):
    """Ask OSRM for the shortest ordered route through the supplied readings.

    The Route service returns a snapped waypoint for every input coordinate
    and one geometry traversing each consecutive pair in order.
    """
    if budget[0] <= 0 or (deadline is not None and time.monotonic() >= deadline):
        return None
    base = str(_setting('LOCATION_ROUTING_BASE_URL', DEFAULT_BASE_URL)).strip().rstrip('/')
    if not base:
        return None
    profile = str(_setting('LOCATION_ROUTING_PROFILE', 'driving'))
    timeout = float(_setting('LOCATION_ROUTING_TIMEOUT', 6))
    coordinates = ';'.join(f"{point['lng']:.6f},{point['lat']:.6f}" for point in points)
    url = f'{base}/route/v1/{profile}/{coordinates}'
    params = {
        'geometries': 'geojson',
        'overview': 'full',
        'steps': 'true',
        'continue_straight': 'false',
    }
    key = 'loc-route-v2:' + hashlib.sha1(
        f'{url}|{sorted(params.items())}'.encode()
    ).hexdigest()
    cached = _cache_get(key)
    if cached is not None:
        return cached or None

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
    if not isinstance(data, dict) or data.get('code') != 'Ok':
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None

    waypoints = data.get('waypoints') or []
    routes = data.get('routes') or []
    if len(waypoints) != len(points) or not routes or not isinstance(routes[0], dict):
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None
    if any(
        not isinstance(item, dict)
        or not isinstance(item.get('location'), list)
        or len(item['location']) < 2
        for item in waypoints
    ):
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None

    legs = routes[0].get('legs') or []
    if len(legs) != len(points) - 1:
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None

    routed_legs = []
    for index, leg in enumerate(legs):
        start_lng, start_lat = waypoints[index]['location'][:2]
        end_lng, end_lat = waypoints[index + 1]['location'][:2]
        path = [[round(float(start_lat), 6), round(float(start_lng), 6)]]
        for step in leg.get('steps') or []:
            geometry = step.get('geometry') or {}
            for pair in geometry.get('coordinates') or []:
                try:
                    lng, lat = float(pair[0]), float(pair[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if math.isfinite(lat) and math.isfinite(lng):
                    point = [round(lat, 6), round(lng, 6)]
                    if point != path[-1]:
                        path.append(point)
        end_point = [round(float(end_lat), 6), round(float(end_lng), 6)]
        if end_point != path[-1]:
            path.append(end_point)
        elif len(path) == 1:
            # Two readings can snap to the same road point; retain a valid
            # zero-length leg instead of discarding every route for the day.
            path.append(end_point)
        if len(path) < 2:
            _cache_set(key, [], FAILURE_CACHE_SECONDS)
            return None
        routed_legs.append(path)

    _cache_set(key, routed_legs, CACHE_SECONDS)
    return routed_legs


def _format_minutes(minutes: int) -> str:
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def road_paths_for_staff(readings, *, deadline=None):
    """Return shortest street routes between all consecutive timed readings."""
    if not enabled():
        return []
    points = _clean(readings)
    if len(points) < 2:
        return []

    budget = [MAX_ROUTE_ATTEMPTS]
    chunks = []
    # Keep every reading, including short/stationary hops and long gaps.
    # Overlap chunks by one waypoint to retain the route between chunk edges.
    step = MAX_WAYPOINTS - 1
    for start in range(0, len(points) - 1, step):
        chunk = points[start : start + MAX_WAYPOINTS]
        if len(chunk) < 2:
            continue
        legs = _route_chunk(chunk, budget, deadline)
        if not legs:
            return []
        chunks.extend(legs)
        if budget[0] <= 0 or (deadline is not None and time.monotonic() >= deadline):
            if start + step < len(points) - 1:
                return []

    if not chunks:
        return []
    return [
        {
            'start': _format_minutes(points[index]['minutes']),
            'end': _format_minutes(points[index + 1]['minutes']),
            'points': path,
        }
        for index, path in enumerate(chunks)
    ]
