import { describe, expect, it } from 'vitest';
import {
  buildTrailSegments,
  catmullRom,
  haversineMeters,
  segmentPolylines,
  smoothPoints,
  trailDistanceMeters,
  type TrailPoint,
} from '../trail';

const minutesOf = (time: string) => {
  const [h, m] = time.split(':').map(Number);
  return h * 60 + m;
};

const point = (
  lat: number,
  lng: number,
  time: string,
  accuracy: number | null = 20
): TrailPoint => ({
  lat,
  lng,
  time,
  minutes: minutesOf(time),
  accuracy,
  inOffice: true,
});

describe('buildTrailSegments', () => {
  it('splits a day at silences longer than the gap threshold', () => {
    const segments = buildTrailSegments([
      { time: '09:00', latitude: '6.5000', longitude: '3.3000' },
      { time: '09:02', latitude: '6.5001', longitude: '3.3001' },
      { time: '09:30', latitude: '6.5010', longitude: '3.3010' },
    ]);

    expect(segments).toHaveLength(2);
    expect(segments[0].points).toHaveLength(2);
    expect(segments[1].points).toHaveLength(1);
    // A run of two readings is a straight line between them.
    expect(segments[0].path).toEqual([
      [6.5, 3.3],
      [6.5001, 3.3001],
    ]);
  });

  it('ignores readings with missing or impossible coordinates', () => {
    const segments = buildTrailSegments([
      { time: '09:00', latitude: 'not-a-number', longitude: '3.3' },
      { time: '09:01', latitude: '99', longitude: '3.3' },
      { time: 'bad', latitude: '6.5', longitude: '3.3' },
      { time: '09:04', latitude: '6.5', longitude: '3.3002' },
    ]);

    expect(segments).toHaveLength(1);
    expect(segments[0].points).toHaveLength(1);
  });

  it('keeps every reading on the segment for exact dots and popups', () => {
    const segments = buildTrailSegments([
      { time: '09:00', latitude: '6.5', longitude: '3.3', accuracy_meters: 15, in_office: false },
    ]);

    expect(segments[0].points[0]).toMatchObject({
      lat: 6.5,
      lng: 3.3,
      minutes: 540,
      accuracy: 15,
      inOffice: false,
    });
  });
});

describe('smoothPoints', () => {
  it('pins the first and last readings so the trail starts and ends where they did', () => {
    const points = [
      point(6.5, 3.3, '09:00'),
      point(6.5001, 3.3001, '09:02'),
      point(6.5002, 3.3002, '09:04'),
    ];
    const path = smoothPoints(points, 6);

    expect(path[0]).toEqual([6.5, 3.3]);
    expect(path[path.length - 1]).toEqual([6.5002, 3.3002]);
    expect(path.length).toBeGreaterThan(points.length);
  });

  it('passes exactly through every actual reading, even a poor fix', () => {
    const points = [
      point(6.5, 3.3, '09:00', 10),
      point(6.5, 3.3001, '09:02', 15),
      point(6.5, 3.31, '09:04', 5000), // ~1 km east: kept because it is real data
      point(6.5, 3.3002, '09:06', 10),
    ];
    const subdivisions = 5;
    const path = smoothPoints(points, subdivisions);

    points.forEach((reading, index) => {
      const [lat, lng] = path[index * subdivisions];
      expect(lat).toBeCloseTo(reading.lat, 6);
      expect(lng).toBeCloseTo(reading.lng, 6);
    });
  });

  it('leaves short runs alone', () => {
    expect(smoothPoints([point(6.5, 3.3, '09:00')])).toEqual([[6.5, 3.3]]);
    expect(smoothPoints([point(6.5, 3.3, '09:00'), point(6.5001, 3.3001, '09:02')])).toEqual([
      [6.5, 3.3],
      [6.5001, 3.3001],
    ]);
  });
});

describe('distance helpers', () => {
  it('measures a short hop in metres', () => {
    const metres = haversineMeters([0, 0], [0.001, 0]);
    expect(metres).toBeGreaterThan(110);
    expect(metres).toBeLessThan(112);
  });

  it('adds up the length of every trail segment', () => {
    const segments = buildTrailSegments([
      { time: '09:00', latitude: '0', longitude: '0' },
      { time: '09:02', latitude: '0', longitude: '0.001' },
    ]);
    expect(trailDistanceMeters(segments)).toBeGreaterThan(110);
  });
});

describe('catmullRom', () => {
  it('passes through the control points at t=0 and t=1', () => {
    expect(catmullRom(1, 2, 3, 4, 0)).toBeCloseTo(2);
    expect(catmullRom(1, 2, 3, 4, 1)).toBeCloseTo(3);
  });
});

describe('segmentPolylines', () => {
  const segment = buildTrailSegments([
    { time: '09:00', latitude: '6.5', longitude: '3.3' },
    { time: '09:02', latitude: '6.5001', longitude: '3.3001' },
    { time: '09:04', latitude: '6.5002', longitude: '3.3002' },
  ])[0];

  const road: [number, number][] = [
    [6.5, 3.3],
    [6.50005, 3.30015],
    [6.5002, 3.3002],
  ];

  it('prefers a street route that covers this run', () => {
    expect(
      segmentPolylines(segment, {
        smooth: true,
        roads: [{ start: '09:00', end: '09:04', points: road }],
      })
    ).toEqual([road]);
  });

  it('ignores a street route for a different time of day', () => {
    expect(
      segmentPolylines(segment, {
        smooth: true,
        roads: [{ start: '11:00', end: '11:20', points: road }],
      })
    ).toEqual([segment.path]);
  });

  it('falls back to the fitted curve when there is no street route', () => {
    expect(segmentPolylines(segment, { smooth: true })).toEqual([segment.path]);
  });

  it('joins the actual readings with straight lines when the curve is off', () => {
    expect(segmentPolylines(segment, { smooth: false })).toEqual([
      [
        [6.5, 3.3],
        [6.5001, 3.3001],
        [6.5002, 3.3002],
      ],
    ]);
  });
});
