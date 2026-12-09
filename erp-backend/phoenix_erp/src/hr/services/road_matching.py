"""Street routing for the Staff Location Map.

For every pair of consecutive readings the map wants joined, each reading is
snapped to its nearest street and the shortest road route between the two
snapped points is returned (OSRM Route service). Reading 1 -> 2, then
2 -> 3, and so on, so the legs join up into one line in time order.

The map, not this module, decides which pairs to join: it leaves out pairs
inside one place (desk drift), readings with poor GPS accuracy and one-off
GPS spikes, and marks pairs across a long silence so they are drawn dashed.
It sends those as chains of points; consecutive points in a chain are one
leg each.

Routing is off unless an administrator enables it and configures a server.
Results are cached per chunk. Every failure is soft and per chunk: the legs
of a chunk that could not be routed come back as None, and the map draws
them as straight lines while every other leg keeps its street route.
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
# Waypoints per OSRM request; chunks overlap by one point so no leg is lost.
MAX_WAYPOINTS = 50
# OSRM requests one map request may make (cached chunks don't count).
MAX_ROUTE_ATTEMPTS = 40
# Limits on what the map may ask for in one request.
MAX_CHAINS = 500
MAX_POINTS_PER_CHAIN = 1000
MAX_POINTS_TOTAL = 5000
CACHE_SECONDS = 6 * 60 * 60
FAILURE_CACHE_SECONDS = 5 * 60


class InvalidChains(ValueError):
    """The request's chains are malformed or too large."""


def _setting(name, default):
    return getattr(settings, name, default)


def enabled() -> bool:
    """Whether street routing is enabled and has a configured OSRM server."""
    return bool(_setting('LOCATION_ROUTING_ENABLED', False)) and bool(
        str(_setting('LOCATION_ROUTING_BASE_URL', DEFAULT_BASE_URL)).strip()
    )


def provider_name() -> str:
    return _setting('LOCATION_ROUTING_LABEL', 'OpenStreetMap routing')


def parse_chains(raw):
    """Validate the map's chains: a list of {'id', 'points': [[lat, lng], ...]}.

    Returns [(id, [(lat, lng), ...]), ...]; raises InvalidChains.
    """
    if not isinstance(raw, list):
        raise InvalidChains('chains must be a list.')
    if len(raw) > MAX_CHAINS:
        raise InvalidChains(f'At most {MAX_CHAINS} chains per request.')
    chains = []
    total = 0
    for item in raw:
        if not isinstance(item, dict):
            raise InvalidChains('Each chain must be an object.')
        chain_id = str(item.get('id', ''))[:64]
        points_raw = item.get('points')
        if not isinstance(points_raw, list) or len(points_raw) < 2:
            raise InvalidChains('Each chain needs at least two points.')
        if len(points_raw) > MAX_POINTS_PER_CHAIN:
            raise InvalidChains(f'At most {MAX_POINTS_PER_CHAIN} points per chain.')
        points = []
        for pair in points_raw:
            try:
                lat, lng = float(pair[0]), float(pair[1])
            except (TypeError, ValueError, IndexError):
                raise InvalidChains('Each point must be [latitude, longitude].')
            if not (math.isfinite(lat) and math.isfinite(lng)):
                raise InvalidChains('Coordinates must be finite numbers.')
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise InvalidChains('Coordinates are out of range.')
            points.append((lat, lng))
        total += len(points)
        if total > MAX_POINTS_TOTAL:
            raise InvalidChains(f'At most {MAX_POINTS_TOTAL} points per request.')
        chains.append((chain_id, points))
    return chains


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
    """Snap each point to a street and route each consecutive pair.

    Returns one [[lat, lng], ...] path per leg (len(points) - 1 of them),
    or None if the chunk could not be routed.
    """
    base = str(_setting('LOCATION_ROUTING_BASE_URL', DEFAULT_BASE_URL)).strip().rstrip('/')
    if not base:
        return None
    profile = str(_setting('LOCATION_ROUTING_PROFILE', 'driving'))
    timeout = float(_setting('LOCATION_ROUTING_TIMEOUT', 6))
    coordinates = ';'.join(f'{lng:.6f},{lat:.6f}' for lat, lng in points)
    url = f'{base}/route/v1/{profile}/{coordinates}'
    params = {
        'geometries': 'geojson',
        'overview': 'false',
        'steps': 'true',
        'continue_straight': 'false',
    }
    key = 'loc-route-v3:' + hashlib.sha1(f'{url}|{sorted(params.items())}'.encode()).hexdigest()
    cached = _cache_get(key)
    if cached is not None:
        return cached or None  # [] remembers a recent failure

    if budget[0] <= 0 or (deadline is not None and time.monotonic() >= deadline):
        return None
    remaining = timeout
    if deadline is not None:
        remaining = min(remaining, deadline - time.monotonic())
        if remaining <= 0:
            return None
    budget[0] -= 1
    try:
        response = requests.get(
            url, params=params, timeout=remaining,
            headers={'User-Agent': 'PhoenixERP-location-map'},
        )
        data = response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError) as exc:
        logger.debug('OSRM route request failed: %s', exc)
        data = None

    legs = _legs_from_response(data, points)
    if legs is None:
        _cache_set(key, [], FAILURE_CACHE_SECONDS)
        return None
    _cache_set(key, legs, CACHE_SECONDS)
    return legs


def _legs_from_response(data, points):
    if not isinstance(data, dict) or data.get('code') != 'Ok':
        return None
    waypoints = data.get('waypoints') or []
    routes = data.get('routes') or []
    if len(waypoints) != len(points) or not routes or not isinstance(routes[0], dict):
        return None
    legs = routes[0].get('legs') or []
    if len(legs) != len(points) - 1:
        return None
    snapped = []
    for item in waypoints:
        location = item.get('location') if isinstance(item, dict) else None
        try:
            snapped.append([round(float(location[1]), 6), round(float(location[0]), 6)])
        except (TypeError, ValueError, IndexError):
            return None

    out = []
    for index, leg in enumerate(legs):
        path = [snapped[index]]
        for step in (leg.get('steps') or []) if isinstance(leg, dict) else []:
            geometry = step.get('geometry') if isinstance(step, dict) else None
            for pair in (geometry or {}).get('coordinates') or []:
                try:
                    lng, lat = float(pair[0]), float(pair[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if math.isfinite(lat) and math.isfinite(lng):
                    point = [round(lat, 6), round(lng, 6)]
                    if point != path[-1]:
                        path.append(point)
        end = snapped[index + 1]
        if end != path[-1] or len(path) == 1:
            # Two readings can snap to the same street point: a zero-length
            # leg is still a valid leg.
            path.append(end)
        out.append(path)
    return out


def route_chains(chains, *, deadline=None):
    """Street paths for each chain's legs.

    `chains` is parse_chains() output. Returns [{'id', 'legs': [path|None]}]
    with one entry per leg (len(points) - 1). A leg is None when its chunk
    could not be routed (server down, no route, request budget spent).
    """
    budget = [MAX_ROUTE_ATTEMPTS]
    out = []
    step = MAX_WAYPOINTS - 1
    for chain_id, points in chains:
        legs = []
        for start in range(0, len(points) - 1, step):
            chunk = points[start : start + MAX_WAYPOINTS]
            routed = _route_chunk(chunk, budget, deadline) if enabled() else None
            legs.extend(routed if routed else [None] * (len(chunk) - 1))
        out.append({'id': chain_id, 'legs': legs})
    return out
