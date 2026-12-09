/**
 * Turn one person's location readings into a day timeline of places and
 * journeys, the way a phone's location history does:
 *
 *   stay  - a place they were for a while (a centre, how far the readings
 *           spread around it, and from/to times);
 *   move  - travel between places, through the readings taken on the way;
 *   gap   - a silence (Phoenix closed, offline) longer than `gapMinutes`.
 *
 * Phones indoors report positions that wander tens or hundreds of metres.
 * Joining every reading with a straight line makes someone sitting at a desk
 * look like they walked all over the area. This timeline groups the readings
 * into stays, and routeChains() then plans the street line: reading to
 * reading in time order, skipping pairs inside one place.
 *
 * Two kinds of reading are left out of places and the street line (they are
 * still drawn as dots, marked as ignored):
 *   - inaccurate: the phone itself reported poor accuracy;
 *   - spike: a single reading far away from both neighbours, which sit close
 *     together, or a jump faster than a car could travel.
 *
 * Whether a reading is "in office" (inside the saved building radius; readings
 * whose GPS uncertainty overlaps its edge are unclear) says nothing about
 * whether the person moved, so it is only used to label a place as the office.
 */
import { buildTrailSegments, haversineMeters, type TrailPoint, type TrailReading } from './trail';

export type LatLng = [number, number];

export interface TimelineReading extends TrailPoint {
  /** Why the reading was left out of places and routes; null if it was used. */
  ignored: 'inaccurate' | 'spike' | null;
}

export interface StayItem {
  kind: 'stay';
  /** 1-based order among the day's places. */
  number: number;
  center: LatLng;
  /** How far the readings spread around the centre, in metres (at least 25). */
  radius: number;
  startMinutes: number;
  endMinutes: number;
  /** Minutes inside the stay with no readings (Phoenix closed while there). */
  silentMinutes: number;
  readings: TimelineReading[];
  /** Most readings were inside the branch's saved office radius. */
  atOffice: boolean;
}

export interface MoveItem {
  kind: 'move';
  /** The places this move joins (stay centres) plus the readings on the way. */
  path: LatLng[];
  /** Minutes since midnight for each point of `path`. */
  times: number[];
  readings: TimelineReading[];
  startMinutes: number;
  endMinutes: number;
  distanceMeters: number;
}

export interface GapItem {
  kind: 'gap';
  from: LatLng;
  to: LatLng;
  startMinutes: number;
  endMinutes: number;
  distanceMeters: number;
}

export type TimelineItem = StayItem | MoveItem | GapItem;

export interface DayTimeline {
  /** Every valid reading in time order, each marked used or ignored. */
  readings: TimelineReading[];
  items: TimelineItem[];
  /** Distance covered by moves (straight lines between readings), metres. */
  distanceMeters: number;
}

export interface TimelineOptions {
  /** A silence longer than this (minutes) breaks the trail. */
  gapMinutes?: number;
  /** Readings within this many metres of a place's centre belong to it. */
  stayRadiusMeters?: number;
  /** Time someone must stay within the radius for it to count as a place. */
  minStayMinutes?: number;
  /** Readings the phone itself reported as less accurate than this are ignored. */
  maxAccuracyMeters?: number;
}

export const TIMELINE_DEFAULTS = {
  gapMinutes: 10,
  stayRadiusMeters: 100,
  minStayMinutes: 8,
  maxAccuracyMeters: 150,
} as const;

// A single reading at least this far from both neighbours, while they are
// close to each other, is a GPS spike rather than a trip.
const SPIKE_METERS = 150;
// Faster than this between two readings (metres per minute, ~150 km/h) is
// not real travel in a city.
const MAX_METERS_PER_MINUTE = 2500;
// Indoors a phone's fixes can wander further than the default radius; never
// make a place wider than this, or real short walks would disappear.
const MAX_STAY_RADIUS_METERS = 200;
const MIN_DRAWN_RADIUS_METERS = 25;

const toLatLng = (point: { lat: number; lng: number }): LatLng => [point.lat, point.lng];

function centroid(points: { lat: number; lng: number }[]): LatLng {
  let lat = 0;
  let lng = 0;
  for (const point of points) {
    lat += point.lat;
    lng += point.lng;
  }
  return [lat / points.length, lng / points.length];
}

function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function pathLength(path: LatLng[]): number {
  let total = 0;
  for (let i = 1; i < path.length; i += 1) total += haversineMeters(path[i - 1], path[i]);
  return total;
}

/** Mark inaccurate readings and single-reading spikes as ignored. */
function markIgnored(points: TrailPoint[], maxAccuracy: number, gap: number): TimelineReading[] {
  const readings: TimelineReading[] = points.map(point => ({
    ...point,
    ignored: point.accuracy != null && point.accuracy > maxAccuracy ? 'inaccurate' : null,
  }));
  const used = readings.filter(reading => !reading.ignored);
  for (let i = 1; i < used.length - 1; i += 1) {
    const prev = used[i - 1];
    const cur = used[i];
    const next = used[i + 1];
    if (next.minutes - prev.minutes > gap) continue;
    const a = haversineMeters(toLatLng(prev), toLatLng(cur));
    const b = haversineMeters(toLatLng(cur), toLatLng(next));
    const c = haversineMeters(toLatLng(prev), toLatLng(next));
    const shortest = Math.min(a, b);
    const outAndBack = shortest > SPIKE_METERS && c < shortest * 0.35;
    const tooFast =
      a / Math.max(1, cur.minutes - prev.minutes) > MAX_METERS_PER_MINUTE &&
      b / Math.max(1, next.minutes - cur.minutes) > MAX_METERS_PER_MINUTE;
    if (outAndBack || tooFast) cur.ignored = 'spike';
  }
  return readings;
}

interface Block {
  kind: 'stay' | 'move';
  points: TimelineReading[];
}

const blockStart = (block: Block) => block.points[0].minutes;
const blockEnd = (block: Block) => block.points[block.points.length - 1].minutes;

/** The centre of a group of readings, ignoring the ones that wandered off. */
function stayCenter(points: TimelineReading[], radius: number): LatLng {
  const rough = centroid(points);
  const core = points.filter(point => haversineMeters(rough, toLatLng(point)) <= radius);
  return centroid(core.length > 0 ? core : points);
}

function spreadMeters(points: TimelineReading[], center: LatLng): number {
  return Math.max(0, ...points.map(point => haversineMeters(center, toLatLng(point))));
}

/**
 * Split used readings into stay and move blocks in time order.
 * Moves are also split at silences longer than `gap`.
 */
function splitBlocks(
  used: TimelineReading[],
  radius: number,
  minStay: number,
  gap: number
): Block[] {
  const n = used.length;
  // 1. Find stays: the longest run from each reading that stays within the
  //    radius of its own running centre without a long silence.
  const ranges: [number, number][] = [];
  let i = 0;
  while (i < n) {
    let j = i;
    let sumLat = used[i].lat;
    let sumLng = used[i].lng;
    while (j + 1 < n) {
      const next = used[j + 1];
      if (next.minutes - used[j].minutes > gap) break;
      const count = j - i + 1;
      if (haversineMeters([sumLat / count, sumLng / count], toLatLng(next)) > radius) break;
      j += 1;
      sumLat += next.lat;
      sumLng += next.lng;
    }
    if (used[j].minutes - used[i].minutes >= minStay) {
      ranges.push([i, j]);
      i = j + 1;
    } else {
      i += 1;
    }
  }

  const centerOf = ([a, b]: [number, number]) => stayCenter(used.slice(a, b + 1), radius);

  // 2. Grow each stay over neighbouring readings at the same place, even
  //    across a silence (someone who closes Phoenix at their desk and opens
  //    it again is still at the desk).
  for (let k = 0; k < ranges.length; k += 1) {
    let [a, b] = ranges[k];
    const center = centerOf([a, b]);
    // ranges[k - 1] has already grown, so the two never overlap.
    const floor = k > 0 ? ranges[k - 1][1] + 1 : 0;
    const ceiling = k < ranges.length - 1 ? ranges[k + 1][0] - 1 : n - 1;
    while (a > floor && haversineMeters(center, toLatLng(used[a - 1])) <= radius) a -= 1;
    while (b < ceiling && haversineMeters(center, toLatLng(used[b + 1])) <= radius) b += 1;
    ranges[k] = [a, b];
  }

  // 3. Merge consecutive stays at the same place when at most two stray
  //    readings separate them (a short wander of the GPS, not a trip).
  const merged: [number, number][] = [];
  for (const range of ranges) {
    const last = merged[merged.length - 1];
    if (
      last &&
      range[0] - last[1] - 1 <= 2 &&
      haversineMeters(centerOf(last), centerOf(range)) <= radius
    ) {
      last[1] = range[1];
    } else {
      merged.push([range[0], range[1]]);
    }
  }

  // 4. Everything outside a stay is travel, split at long silences.
  const blocks: Block[] = [];
  let cursor = 0;
  const pushMoves = (from: number, to: number) => {
    let run: TimelineReading[] = [];
    for (let k = from; k <= to; k += 1) {
      if (run.length > 0 && used[k].minutes - run[run.length - 1].minutes > gap) {
        blocks.push({ kind: 'move', points: run });
        run = [];
      }
      run.push(used[k]);
    }
    if (run.length > 0) blocks.push({ kind: 'move', points: run });
  };
  for (const [a, b] of merged) {
    if (a > cursor) pushMoves(cursor, a - 1);
    blocks.push({ kind: 'stay', points: used.slice(a, b + 1) });
    cursor = b + 1;
  }
  if (cursor < n) pushMoves(cursor, n - 1);

  // 5. A short burst of readings cut off by silences on both sides, all in
  //    one spot, is a brief stop rather than travel.
  return blocks.map((block, k) => {
    if (block.kind !== 'move') return block;
    const prev = blocks[k - 1];
    const next = blocks[k + 1];
    const joinedBefore = prev && blockStart(block) - blockEnd(prev) <= gap;
    const joinedAfter = next && blockStart(next) - blockEnd(block) <= gap;
    if (joinedBefore || joinedAfter) return block;
    const center = stayCenter(block.points, radius);
    return spreadMeters(block.points, center) <= radius ? { ...block, kind: 'stay' } : block;
  });
}

function silentMinutesIn(points: TimelineReading[], gap: number): number {
  let silent = 0;
  for (let i = 1; i < points.length; i += 1) {
    const span = points[i].minutes - points[i - 1].minutes;
    if (span > gap) silent += span;
  }
  return silent;
}

/** Build one person's day timeline from their raw readings. */
export function buildDayTimeline(
  readings: TrailReading[] | null | undefined,
  options: TimelineOptions = {}
): DayTimeline {
  const gap = options.gapMinutes ?? TIMELINE_DEFAULTS.gapMinutes;
  const minStay = options.minStayMinutes ?? TIMELINE_DEFAULTS.minStayMinutes;
  const maxAccuracy = options.maxAccuracyMeters ?? TIMELINE_DEFAULTS.maxAccuracyMeters;

  // One run for the whole day: silences are handled below, not by splitting.
  const points = buildTrailSegments(readings, { gapMinutes: Number.POSITIVE_INFINITY })
    .flatMap(segment => segment.points)
    .sort((a, b) => a.minutes - b.minutes);
  const all = markIgnored(points, maxAccuracy, gap);
  const used = all.filter(reading => !reading.ignored);

  // Widen places for phones that report poor (but acceptable) accuracy.
  const typicalAccuracy = median(
    used.map(reading => reading.accuracy).filter((value): value is number => value != null)
  );
  const radius =
    options.stayRadiusMeters ??
    Math.min(
      MAX_STAY_RADIUS_METERS,
      Math.max(TIMELINE_DEFAULTS.stayRadiusMeters, typicalAccuracy ?? 0)
    );

  const blocks = splitBlocks(used, radius, minStay, gap);

  // Stays first, so moves can be anchored to their neighbours' centres.
  const stays = new Map<Block, StayItem>();
  let number = 0;
  for (const block of blocks) {
    if (block.kind !== 'stay') continue;
    const center = stayCenter(block.points, radius);
    number += 1;
    stays.set(block, {
      kind: 'stay',
      number,
      center,
      radius: Math.max(
        MIN_DRAWN_RADIUS_METERS,
        spreadMeters(
          block.points.filter(point => haversineMeters(center, toLatLng(point)) <= radius),
          center
        )
      ),
      startMinutes: blockStart(block),
      endMinutes: blockEnd(block),
      silentMinutes: silentMinutesIn(block.points, gap),
      readings: block.points,
      atOffice:
        block.points.filter(point => point.inOffice === true).length > block.points.length / 2,
    });
  }

  const endPoint = (block: Block): LatLng =>
    stays.get(block)?.center ?? toLatLng(block.points[block.points.length - 1]);
  const startPoint = (block: Block): LatLng =>
    stays.get(block)?.center ?? toLatLng(block.points[0]);

  const items: TimelineItem[] = [];
  blocks.forEach((block, k) => {
    const prev = blocks[k - 1];
    const next = blocks[k + 1];
    if (prev) {
      const silence = blockStart(block) - blockEnd(prev);
      const from = endPoint(prev);
      const to = startPoint(block);
      if (silence > gap) {
        items.push({
          kind: 'gap',
          from,
          to,
          startMinutes: blockEnd(prev),
          endMinutes: blockStart(block),
          distanceMeters: haversineMeters(from, to),
        });
      } else if (prev.kind === 'stay' && block.kind === 'stay') {
        // Left one place and arrived at the next between two readings.
        const distance = haversineMeters(from, to);
        items.push({
          kind: 'move',
          path: [from, to],
          times: [blockEnd(prev), blockStart(block)],
          readings: [],
          startMinutes: blockEnd(prev),
          endMinutes: blockStart(block),
          distanceMeters: distance,
        });
      }
    }

    const stay = stays.get(block);
    if (stay) {
      items.push(stay);
      return;
    }

    const path: LatLng[] = block.points.map(toLatLng);
    const times = block.points.map(point => point.minutes);
    if (prev && stays.has(prev) && blockStart(block) - blockEnd(prev) <= gap) {
      path.unshift(endPoint(prev));
      times.unshift(blockEnd(prev));
    }
    if (next && stays.has(next) && blockStart(next) - blockEnd(block) <= gap) {
      path.push(startPoint(next));
      times.push(blockStart(next));
    }
    items.push({
      kind: 'move',
      path,
      times,
      readings: block.points,
      startMinutes: times[0],
      endMinutes: times[times.length - 1],
      distanceMeters: pathLength(path),
    });
  });

  const distanceMeters = items.reduce(
    (sum, item) => sum + (item.kind === 'move' ? item.distanceMeters : 0),
    0
  );
  return { readings: all, items, distanceMeters };
}

export interface Playhead {
  position: LatLng;
  state: 'stay' | 'move';
  item: StayItem | MoveItem;
}

/**
 * Where the person was at `minute`: a place's centre during a stay, a point
 * along the route during a move (along the drawn street leg when there is
 * one), or null during a silence or outside the readings, so the marker
 * never travels along a path nobody recorded.
 */
export function positionAt(
  timeline: DayTimeline,
  minute: number,
  legs?: DrawnLeg[] | null
): Playhead | null {
  for (const item of timeline.items) {
    if (minute < item.startMinutes || minute > item.endMinutes) continue;
    if (item.kind === 'gap') return null;
    if (item.kind === 'stay') return { position: item.center, state: 'stay', item };

    const leg = legs?.find(
      candidate =>
        !candidate.silence &&
        candidate.path.length >= 2 &&
        minute >= candidate.startMinutes &&
        minute <= candidate.endMinutes
    );
    if (leg) {
      const span = leg.endMinutes - leg.startMinutes;
      return {
        position: pointAlong(leg.path, span > 0 ? (minute - leg.startMinutes) / span : 1),
        state: 'move',
        item,
      };
    }

    for (let i = 1; i < item.path.length; i += 1) {
      const t0 = item.times[i - 1];
      const t1 = item.times[i];
      if (minute > t1) continue;
      const f = t1 > t0 ? (minute - t0) / (t1 - t0) : 1;
      return { position: pointAlong([item.path[i - 1], item.path[i]], f), state: 'move', item };
    }
    return { position: item.path[item.path.length - 1], state: 'move', item };
  }
  return null;
}

/** The point `fraction` (0..1) of the way along a line, by distance. */
export function pointAlong(path: LatLng[], fraction: number): LatLng {
  if (path.length === 1) return path[0];
  const lengths = path.slice(1).map((point, i) => haversineMeters(path[i], point));
  const total = lengths.reduce((sum, length) => sum + length, 0);
  let remaining = total * Math.min(1, Math.max(0, fraction));
  for (let i = 0; i < lengths.length; i += 1) {
    if (remaining <= lengths[i] || i === lengths.length - 1) {
      const f = lengths[i] > 0 ? Math.min(1, remaining / lengths[i]) : 1;
      const [lat0, lng0] = path[i];
      const [lat1, lng1] = path[i + 1];
      return [lat0 + (lat1 - lat0) * f, lng0 + (lng1 - lng0) * f];
    }
    remaining -= lengths[i];
  }
  return path[path.length - 1];
}

/**
 * One reading-to-reading leg of the day's line: the person was at `from`,
 * then at `to`. `silence` marks a pair with more than the gap threshold
 * between them (Phoenix closed or offline), drawn dashed because nobody
 * recorded the way they went.
 */
export interface RouteLeg {
  from: TimelineReading;
  to: TimelineReading;
  silence: boolean;
}

/** Consecutive legs sharing their end points, routed in one request. */
export interface RouteChain {
  points: LatLng[];
  legs: RouteLeg[];
}

/**
 * The reading pairs to join with street routes, in time order.
 *
 * Reading 1 -> 2, 2 -> 3, ... over the readings that were used (inaccurate
 * fixes and GPS spikes are skipped, so the line runs from the reading before
 * one straight to the reading after it). A pair with both readings inside
 * the same place is left out: that is a phone drifting at a desk, and the
 * place's pin and circle already show that time. Legs that join up end to
 * start form one chain.
 */
export function routeChains(
  timeline: DayTimeline,
  gapMinutes: number = TIMELINE_DEFAULTS.gapMinutes
): RouteChain[] {
  const stayOf = new Map<TimelineReading, StayItem>();
  for (const item of timeline.items) {
    if (item.kind !== 'stay') continue;
    for (const reading of item.readings) stayOf.set(reading, item);
  }
  const used = timeline.readings.filter(reading => !reading.ignored);

  const chains: RouteChain[] = [];
  let current: RouteChain | null = null;
  for (let i = 1; i < used.length; i += 1) {
    const from = used[i - 1];
    const to = used[i];
    const place = stayOf.get(from);
    if (place && place === stayOf.get(to)) {
      current = null;
      continue;
    }
    const leg: RouteLeg = { from, to, silence: to.minutes - from.minutes > gapMinutes };
    if (current === null) {
      current = { points: [toLatLng(from)], legs: [] };
      chains.push(current);
    }
    current.points.push(toLatLng(to));
    current.legs.push(leg);
  }
  return chains;
}

/** A leg ready to draw: along the streets if routed, else a straight line. */
export interface DrawnLeg {
  path: LatLng[];
  routed: boolean;
  silence: boolean;
  startMinutes: number;
  endMinutes: number;
  distanceMeters: number;
}

/**
 * Pair each planned leg with its street route (`routed[c][l]` for chain c,
 * leg l; null or missing when it couldn't be routed, drawn straight).
 */
export function drawLegs(chains: RouteChain[], routed?: (LatLng[] | null)[][] | null): DrawnLeg[] {
  const out: DrawnLeg[] = [];
  chains.forEach((chain, c) => {
    chain.legs.forEach((leg, l) => {
      const road = routed?.[c]?.[l];
      const path: LatLng[] =
        road && road.length >= 2 ? road : [toLatLng(leg.from), toLatLng(leg.to)];
      out.push({
        path,
        routed: Boolean(road && road.length >= 2),
        silence: leg.silence,
        startMinutes: leg.from.minutes,
        endMinutes: leg.to.minutes,
        distanceMeters: pathLength(path),
      });
    });
  });
  return out;
}

/** "08:05" from minutes since midnight. */
export function formatClock(minutes: number): string {
  const total = Math.max(0, Math.round(minutes));
  return `${String(Math.floor(total / 60) % 24).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
}

/** "1h 05m" / "12m" for a duration in minutes. */
export function formatDuration(minutes: number): string {
  const total = Math.max(0, Math.round(minutes));
  if (total < 60) return `${total}m`;
  return `${Math.floor(total / 60)}h ${String(total % 60).padStart(2, '0')}m`;
}

export const formatDistance = (metres: number) =>
  metres >= 1000 ? `${(metres / 1000).toFixed(1)} km` : `${Math.round(metres)} m`;
