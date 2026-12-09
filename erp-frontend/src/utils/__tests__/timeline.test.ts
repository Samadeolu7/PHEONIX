import { describe, expect, it } from 'vitest';
import {
  buildDayTimeline,
  formatClock,
  formatDuration,
  positionAt,
  roadPathForMove,
  type MoveItem,
  type StayItem,
} from '../timeline';
import type { TrailReading } from '../trail';

const ORIGIN = { lat: 6.5, lng: 3.3 };
const M_PER_LAT = 110_540;
const M_PER_LNG = 111_320 * Math.cos((ORIGIN.lat * Math.PI) / 180);

/** A reading `north` / `east` metres from the origin at "HH:MM". */
function at(
  time: string,
  north: number,
  east: number,
  extra: Partial<TrailReading> = {}
): TrailReading {
  return {
    time,
    latitude: ORIGIN.lat + north / M_PER_LAT,
    longitude: ORIGIN.lng + east / M_PER_LNG,
    accuracy_meters: 20,
    in_office: true,
    ...extra,
  };
}

const clock = (minutes: number) => formatClock(minutes);

/** Readings every 2 minutes from `from` to `to`, wobbling around a point. */
function sitting(from: number, to: number, north: number, east: number, wobble = 30) {
  const out: TrailReading[] = [];
  let k = 0;
  for (let m = from; m <= to; m += 2, k += 1) {
    const dn = ((k * 37) % 7) / 6 - 0.5; // deterministic -0.5..0.5
    const de = ((k * 53) % 5) / 4 - 0.5;
    out.push(at(clock(m), north + dn * wobble, east + de * wobble));
  }
  return out;
}

const stays = (items: ReturnType<typeof buildDayTimeline>['items']) =>
  items.filter((item): item is StayItem => item.kind === 'stay');
const moves = (items: ReturnType<typeof buildDayTimeline>['items']) =>
  items.filter((item): item is MoveItem => item.kind === 'move');

describe('buildDayTimeline', () => {
  it('draws a journey even when every reading counts as "in office"', () => {
    // At the desk, walk 600 m east, stay, walk back. The clock-in radius plus
    // GPS allowance covers all of it, so every reading is in_office=true;
    // the walk must still show as travel.
    const readings = [
      ...sitting(9 * 60, 10 * 60, 0, 0),
      at('10:02', 0, 150),
      at('10:04', 0, 300),
      at('10:06', 0, 450),
      ...sitting(10 * 60 + 8, 10 * 60 + 40, 0, 600),
      at('10:42', 0, 450),
      at('10:44', 0, 300),
      at('10:46', 0, 150),
      ...sitting(10 * 60 + 48, 11 * 60 + 30, 0, 0),
    ];
    const timeline = buildDayTimeline(readings);

    expect(stays(timeline.items).map(stay => stay.number)).toEqual([1, 2, 3]);
    expect(moves(timeline.items)).toHaveLength(2);
    expect(timeline.items.map(item => item.kind)).toEqual(['stay', 'move', 'stay', 'move', 'stay']);
    expect(timeline.distanceMeters).toBeGreaterThan(1000);
    expect(timeline.distanceMeters).toBeLessThan(1400);
    const [first, , last] = stays(timeline.items);
    expect(first.startMinutes).toBe(9 * 60);
    expect(last.endMinutes).toBe(11 * 60 + 30);
  });

  it('treats desk drift as one place with no travel', () => {
    const timeline = buildDayTimeline(sitting(9 * 60, 12 * 60, 0, 0, 120));
    expect(timeline.items).toHaveLength(1);
    expect(timeline.items[0].kind).toBe('stay');
    expect(timeline.distanceMeters).toBe(0);
  });

  it('ignores a one-off GPS spike and inaccurate fixes', () => {
    const readings = sitting(9 * 60, 10 * 60, 0, 0);
    readings[10] = at(readings[10].time, 0, 500);
    readings[20] = { ...readings[20], accuracy_meters: 400 };
    const timeline = buildDayTimeline(readings);

    expect(timeline.readings[10].ignored).toBe('spike');
    expect(timeline.readings[20].ignored).toBe('inaccurate');
    expect(timeline.items.map(item => item.kind)).toEqual(['stay']);
  });

  it('keeps one place across a silence when they reappear in the same spot', () => {
    const timeline = buildDayTimeline([
      ...sitting(9 * 60, 9 * 60 + 30, 0, 0),
      ...sitting(10 * 60 + 30, 11 * 60, 0, 0),
    ]);
    expect(timeline.items).toHaveLength(1);
    const stay = timeline.items[0] as StayItem;
    expect(stay.startMinutes).toBe(9 * 60);
    expect(stay.endMinutes).toBe(11 * 60);
    expect(stay.silentMinutes).toBe(60);
  });

  it('marks a silence after which they reappear elsewhere, without inventing a route', () => {
    const timeline = buildDayTimeline([
      ...sitting(9 * 60, 9 * 60 + 30, 0, 0),
      ...sitting(10 * 60 + 30, 11 * 60, 0, 2000),
    ]);
    expect(timeline.items.map(item => item.kind)).toEqual(['stay', 'gap', 'stay']);
    expect(timeline.items[1].kind === 'gap' && timeline.items[1].distanceMeters).toBeGreaterThan(
      1900
    );
    expect(timeline.distanceMeters).toBe(0);
  });

  it('labels a place as the office only when most readings were in the radius', () => {
    const away = sitting(9 * 60, 9 * 60 + 30, 0, 0).map(r => ({ ...r, in_office: false }));
    expect((buildDayTimeline(away).items[0] as StayItem).atOffice).toBe(false);
    expect(
      (buildDayTimeline(sitting(9 * 60, 9 * 60 + 30, 0, 0)).items[0] as StayItem).atOffice
    ).toBe(true);
  });

  it('shows a short burst of readings in one spot as a brief stop', () => {
    const timeline = buildDayTimeline([at('09:00', 0, 0), at('09:02', 0, 10)]);
    expect(timeline.items.map(item => item.kind)).toEqual(['stay']);
  });
});

describe('positionAt', () => {
  const timeline = buildDayTimeline([
    ...sitting(9 * 60, 9 * 60 + 20, 0, 0, 0),
    at('09:22', 0, 200),
    at('09:24', 0, 400),
    ...sitting(9 * 60 + 26, 9 * 60 + 50, 0, 600, 0),
    ...sitting(11 * 60, 11 * 60 + 20, 0, 600, 0),
  ]);

  it('is the place centre during a stay', () => {
    const where = positionAt(timeline, 9 * 60 + 10);
    expect(where?.state).toBe('stay');
    expect(where?.position[1]).toBeCloseTo(ORIGIN.lng, 5);
  });

  it('moves along the route during a journey', () => {
    const where = positionAt(timeline, 9 * 60 + 23);
    expect(where?.state).toBe('move');
    const east = ((where?.position[1] ?? 0) - ORIGIN.lng) * M_PER_LNG;
    expect(east).toBeGreaterThan(250);
    expect(east).toBeLessThan(350);
  });

  it('is unknown outside the readings', () => {
    expect(positionAt(timeline, 8 * 60)).toBeNull();
    expect(positionAt(timeline, 12 * 60)).toBeNull();
  });
});

describe('roadPathForMove', () => {
  const move: MoveItem = {
    kind: 'move',
    path: [
      [ORIGIN.lat, ORIGIN.lng],
      [ORIGIN.lat, ORIGIN.lng + 400 / M_PER_LNG],
    ],
    times: [9 * 60 + 20, 9 * 60 + 26],
    readings: [],
    startMinutes: 9 * 60 + 20,
    endMinutes: 9 * 60 + 26,
    distanceMeters: 400,
  };
  // A street path for the whole run, including a wiggle at the start desk.
  const road: [number, number][] = [
    [ORIGIN.lat + 30 / M_PER_LAT, ORIGIN.lng - 50 / M_PER_LNG],
    [ORIGIN.lat + 10 / M_PER_LAT, ORIGIN.lng],
    [ORIGIN.lat + 10 / M_PER_LAT, ORIGIN.lng + 200 / M_PER_LNG],
    [ORIGIN.lat + 10 / M_PER_LAT, ORIGIN.lng + 400 / M_PER_LNG],
    [ORIGIN.lat + 30 / M_PER_LAT, ORIGIN.lng + 450 / M_PER_LNG],
  ];

  it('cuts the move out of a longer street run', () => {
    const path = roadPathForMove(move, [{ start: '09:00', end: '09:50', points: road }]);
    expect(path).not.toBeNull();
    expect(path?.slice(1, -1)).toEqual(road.slice(1, 4));
  });

  it('ignores a street run from another time of day', () => {
    expect(roadPathForMove(move, [{ start: '11:00', end: '11:30', points: road }])).toBeNull();
  });
});

describe('formatting', () => {
  it('formats clock times and durations', () => {
    expect(formatClock(9 * 60 + 5)).toBe('09:05');
    expect(formatDuration(45)).toBe('45m');
    expect(formatDuration(125)).toBe('2h 05m');
  });
});
