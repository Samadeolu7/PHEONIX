/**
 * Turn raw StaffLocationPing readings into drawable trail segments.
 *
 * Readings are noisy: phones jump a few dozen metres between fixes, and a
 * person can disappear for a while (Phoenix closed, no signal). Drawing a
 * straight line through every pair of readings therefore looks jagged and
 * invents travel across gaps. This module:
 *   1. splits a day's readings wherever there is a gap longer than
 *      `gapMinutes`, so no line is drawn across a gap, and
 *   2. fits a Catmull-Rom spline through each run.
 *
 * Catmull-Rom is an *interpolating* spline: the curve passes through every
 * actual reading rather than being pulled away from it by a smoothing
 * average. The raw readings stay on each segment (`points`) so the map can
 * draw an exact dot (and its time) for every one of them; the spline only
 * fills in the shape between those dots.
 */

/** The parts of a StaffLocationReading the trail builder needs. */
export interface TrailReading {
  time: string;
  latitude: string | number;
  longitude: string | number;
  accuracy_meters?: number | null;
  in_office?: boolean | null;
}

export interface TrailPoint {
  lat: number;
  lng: number;
  /** Local time label from the reading, e.g. "09:42". */
  time: string;
  /** Minutes since midnight, used to split the trail at gaps. */
  minutes: number;
  /** Phone-reported accuracy in metres, if any. */
  accuracy: number | null;
  inOffice: boolean | null;
}

export interface TrailSegment {
  /** The raw readings in this run, in order. */
  points: TrailPoint[];
  /** Smoothed [lat, lng] pairs ready for a Leaflet polyline. */
  path: [number, number][];
}

export interface TrailOptions {
  /** A silence longer than this (minutes) starts a new segment. */
  gapMinutes?: number;
  /** Curve points generated between each pair of readings. */
  subdivisions?: number;
}

/** Matches the gap rule used by the backend's location log. */
export const DEFAULT_GAP_MINUTES = 10;
const DEFAULT_SUBDIVISIONS = 8;

/** "09:42" (or "09:42:17") -> minutes since midnight; null if malformed. */
function parseMinutes(hhmm: string): number | null {
  const match = /^(\d{1,2}):(\d{2})/.exec(hhmm ?? '');
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (!Number.isFinite(hours) || !Number.isFinite(minutes)) return null;
  if (hours > 23 || minutes > 59) return null;
  return hours * 60 + minutes;
}

/**
 * Split readings into runs separated by long silences and smooth each run.
 * Readings with missing or impossible coordinates are ignored.
 */
export function buildTrailSegments(
  readings: TrailReading[] | null | undefined,
  options: TrailOptions = {}
): TrailSegment[] {
  const gapMinutes = options.gapMinutes ?? DEFAULT_GAP_MINUTES;
  const subdivisions = options.subdivisions ?? DEFAULT_SUBDIVISIONS;

  const runs: TrailPoint[][] = [];
  let run: TrailPoint[] = [];
  let previousMinutes: number | null = null;

  for (const reading of readings ?? []) {
    const lat = Number(reading.latitude);
    const lng = Number(reading.longitude);
    const minutes = parseMinutes(reading.time);
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) continue;
    if (lat < -90 || lat > 90 || lng < -180 || lng > 180) continue;
    if (minutes == null) continue;

    if (run.length > 0 && previousMinutes != null && minutes - previousMinutes > gapMinutes) {
      runs.push(run);
      run = [];
    }
    run.push({
      lat,
      lng,
      time: reading.time,
      minutes,
      accuracy:
        reading.accuracy_meters == null || !Number.isFinite(Number(reading.accuracy_meters))
          ? null
          : Number(reading.accuracy_meters),
      inOffice: reading.in_office ?? null,
    });
    previousMinutes = minutes;
  }
  if (run.length > 0) runs.push(run);

  return runs.map(points => ({ points, path: smoothPoints(points, subdivisions) }));
}

/**
 * Catmull-Rom spline through `points`. Because the spline interpolates, the
 * curve passes exactly through every actual reading (path[i * subdivisions]
 * is reading i), so the fitted line always matches the real dots on the map.
 * Straight lines are returned for runs too short to curve.
 */
export function smoothPoints(
  points: TrailPoint[],
  subdivisions: number = DEFAULT_SUBDIVISIONS
): [number, number][] {
  const raw = points.map(p => [p.lat, p.lng] as [number, number]);
  if (points.length < 3) return raw;

  const originLat = points[0].lat;
  const originLng = points[0].lng;
  // Local planar metres around the first reading. Longitude shrinks with
  // latitude; clamp to keep the maths stable far from the equator.
  const metersPerLng = 111_320 * Math.max(0.1, Math.cos((originLat * Math.PI) / 180));
  const metersPerLat = 110_540;

  const coords = points.map(p => ({
    x: (p.lng - originLng) * metersPerLng,
    y: (p.lat - originLat) * metersPerLat,
  }));

  const toLatLng = (x: number, y: number): [number, number] => [
    originLat + y / metersPerLat,
    originLng + x / metersPerLng,
  ];

  const path: [number, number][] = [];
  const last = coords.length - 1;
  for (let i = 0; i < last; i += 1) {
    const p0 = coords[Math.max(0, i - 1)];
    const p1 = coords[i];
    const p2 = coords[i + 1];
    const p3 = coords[Math.min(last, i + 2)];
    for (let step = 0; step < subdivisions; step += 1) {
      const t = step / subdivisions;
      path.push(
        toLatLng(catmullRom(p0.x, p1.x, p2.x, p3.x, t), catmullRom(p0.y, p1.y, p2.y, p3.y, t))
      );
    }
  }
  path.push(toLatLng(coords[last].x, coords[last].y));
  return path;
}

/**
 * Choose the polylines to draw for one segment.
 *
 * A street route (from the routing service) wins only when it covers this
 * entire segment; otherwise the fitted curve is used, or the
 * raw readings joined with straight lines when curve fitting is switched off.
 * The readings themselves are always drawn separately as dots, so this only
 * decides the line shape.
 */
export function segmentPolylines(
  segment: TrailSegment,
  options: { smooth: boolean; roads?: RoadRun[] | null }
): [number, number][][] {
  // Inside the attendance radius, small phone position changes mostly show
  // GPS drift. Keep the readings visible, but don't draw a false journey.
  if (isStationarySegment(segment)) return [];
  const routed = segmentRoadPaths(segment, options.roads);
  if (routed.length > 0) return routed;
  if (options.smooth) return [segment.path];
  return [segment.points.map(point => [point.lat, point.lng] as [number, number])];
}

/** A segment whose every reading was within the branch's office radius. */
export function isStationarySegment(segment: TrailSegment): boolean {
  return segment.points.length > 0 && segment.points.every(point => point.inOffice === true);
}

/**
 * The street paths that cover one segment.
 *
 * The routing service skips runs that barely move and can drop a run it
 * cannot match, so it answers for the whole day rather than per segment. A
 * path belongs to a segment only when its time window covers the entire
 * segment. Partial paths fall back to the fitted curve so no trail section
 * silently disappears.
 */
export function segmentRoadPaths(
  segment: TrailSegment,
  roads?: RoadRun[] | null
): [number, number][][] {
  if (!roads || roads.length === 0 || segment.points.length === 0) return [];
  const from = segment.points[0].minutes;
  const to = segment.points[segment.points.length - 1].minutes;
  return roads
    .filter(run => {
      const start = parseMinutes(run.start);
      const end = parseMinutes(run.end);
      if (start == null || end == null) return false;
      return start <= from && end >= to;
    })
    .map(run => run.points)
    .filter(points => points.length >= 2);
}

/** One street path, and the readings' times it was routed between. */
export interface RoadRun {
  /** Time of the first reading in the routed run, e.g. "09:42". */
  start: string;
  /** Time of the last reading in the routed run. */
  end: string;
  /** [lat, lng] points along the roads. */
  points: [number, number][];
}

/** One component of a uniform Catmull-Rom spline segment. */
export function catmullRom(p0: number, p1: number, p2: number, p3: number, t: number): number {
  const t2 = t * t;
  const t3 = t2 * t;
  return (
    0.5 *
    (2 * p1 +
      (-p0 + p2) * t +
      (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2 +
      (-p0 + 3 * p1 - 3 * p2 + p3) * t3)
  );
}

/** Total distance along all segments, in metres (for the page's summary). */
export function trailDistanceMeters(segments: TrailSegment[]): number {
  let total = 0;
  for (const segment of segments) {
    if (isStationarySegment(segment)) continue;
    for (let i = 1; i < segment.path.length; i += 1) {
      total += haversineMeters(segment.path[i - 1], segment.path[i]);
    }
  }
  return total;
}

/** Great-circle distance between two [lat, lng] points, in metres. */
export function haversineMeters(a: [number, number], b: [number, number]): number {
  const earthRadius = 6_371_000;
  const toRad = (value: number) => (value * Math.PI) / 180;
  const dLat = toRad(b[0] - a[0]);
  const dLng = toRad(b[1] - a[1]);
  const lat1 = toRad(a[0]);
  const lat2 = toRad(b[0]);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2;
  return 2 * earthRadius * Math.asin(Math.min(1, Math.sqrt(h)));
}
