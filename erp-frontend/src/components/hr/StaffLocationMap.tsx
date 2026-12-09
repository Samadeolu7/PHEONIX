/**
 * Leaflet map for the Staff Locations map report.
 *
 * Deliberately uses Leaflet directly rather than a React wrapper: the map is
 * created once and its layers are rebuilt when the day or filters change, so
 * panning/zooming is never reset by a React re-render.
 *
 * Each person's day is drawn from their timeline (utils/timeline.ts), like a
 * phone's location history:
 *   - places they stayed: a shaded circle with a numbered pin;
 *   - with street routing: reading to reading in time order, each reading
 *     snapped to its nearest street and joined to the next by the shortest
 *     road route (pairs inside one place are left out: that is desk drift);
 *   - without it: journeys between places as fitted curves;
 *   - silences: dashed grey, because nobody recorded the way they went.
 * The raw readings can be shown as small dots underneath (ignored readings
 * hollow), and a playhead marker shows where everyone was at a chosen time.
 */
import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { smoothPoints } from '../../utils/trail';
import {
  formatClock,
  formatDistance,
  formatDuration,
  positionAt,
  type DayTimeline,
  type DrawnLeg,
  type LatLng,
} from '../../utils/timeline';

export interface MapPerson {
  staffId: number;
  name: string;
  /** Line/pin colour for this person. */
  color: string;
  timeline: DayTimeline;
}

export interface MapBranch {
  id: number;
  name: string;
  latitude: number;
  longitude: number;
  /** Clock-in radius in metres; null when the branch has no radius set. */
  radiusMeters: number | null;
}

export interface MapFocus {
  /** What to zoom to: a person, an office, a point, an area, or everything. */
  kind: 'staff' | 'branch' | 'point' | 'bounds' | 'all';
  /** Staff or branch id for 'staff' / 'branch'. */
  id?: number;
  /** A point for 'point', or the points to fit for 'bounds'. */
  coordinates?: LatLng;
  points?: LatLng[];
  /** Changes on every click so clicking the same target again re-centres. */
  nonce: number;
}

interface StaffLocationMapProps {
  people: MapPerson[];
  branches: MapBranch[];
  /** Staff ids currently ticked in the page's legend. */
  visibleStaff: Set<number>;
  /** Fit a curve through a journey's readings when no street path exists. */
  smooth: boolean;
  /**
   * Reading-to-reading legs per staff id, along the streets where they could
   * be routed. When given for a person, these replace the timeline's
   * journeys and silences on the map.
   */
  legs?: Map<number, DrawnLeg[]>;
  /** Draw every raw reading as a small dot. */
  showReadings: boolean;
  /** Minutes since midnight to show everyone's position at, or null. */
  playhead: number | null;
  /** Zoom to this target when it changes (clicking a person or branch). */
  focus?: MapFocus | null;
}

// Fallback view: Nigeria, where the offices are. Only used when there is
// nothing to fit the map to.
const FALLBACK_CENTER: [number, number] = [9.082, 8.6753];

// Clicking a branch zooms to a box this wide (in metres) around its office
// point, rather than the whole clock-in radius, so the streets and the
// readings nearby are actually legible.
const BRANCH_ZOOM_METERS = 500;

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function personPoints(person: MapPerson): LatLng[] {
  return person.timeline.readings
    .filter(reading => !reading.ignored)
    .map(reading => [reading.lat, reading.lng] as LatLng);
}

/** Compass bearing from a to b in degrees (0 = north), for arrow icons. */
function bearing(a: LatLng, b: LatLng): number {
  const toRad = (value: number) => (value * Math.PI) / 180;
  const y = Math.sin(toRad(b[1] - a[1])) * Math.cos(toRad(b[0]));
  const x =
    Math.cos(toRad(a[0])) * Math.sin(toRad(b[0])) -
    Math.sin(toRad(a[0])) * Math.cos(toRad(b[0])) * Math.cos(toRad(b[1] - a[1]));
  return (Math.atan2(y, x) * 180) / Math.PI;
}

/** Points (and their direction) at the given fractions of a line's length. */
function pointsAlong(line: LatLng[], fractions: number[]): { at: LatLng; angle: number }[] {
  const lengths = [0];
  for (let i = 1; i < line.length; i += 1) {
    lengths.push(lengths[i - 1] + L.latLng(line[i - 1]).distanceTo(L.latLng(line[i])));
  }
  const total = lengths[lengths.length - 1];
  if (total <= 0) return [];
  return fractions.map(fraction => {
    const target = total * fraction;
    let i = 1;
    while (i < line.length - 1 && lengths[i] < target) i += 1;
    const span = lengths[i] - lengths[i - 1] || 1;
    const f = (target - lengths[i - 1]) / span;
    const [lat0, lng0] = line[i - 1];
    const [lat1, lng1] = line[i];
    return {
      at: [lat0 + (lat1 - lat0) * f, lng0 + (lng1 - lng0) * f] as LatLng,
      angle: bearing(line[i - 1], line[i]),
    };
  });
}

function arrowIcon(color: string, angle: number): L.DivIcon {
  return L.divIcon({
    className: '',
    iconSize: [14, 14],
    iconAnchor: [7, 7],
    html: `<svg width="14" height="14" viewBox="0 0 14 14" style="transform:rotate(${angle}deg)"><path d="M7 2 L12 11 L7 8.5 L2 11 Z" fill="${color}" stroke="#fff" stroke-width="1.2" stroke-linejoin="round"/></svg>`,
  });
}

function placeIcon(color: string, label: string): L.DivIcon {
  return L.divIcon({
    className: '',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
    html: `<div style="width:24px;height:24px;border-radius:9999px;background:${color};color:#fff;border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.35);display:flex;align-items:center;justify-content:center;font:600 11px system-ui,sans-serif">${escapeHtml(label)}</div>`,
  });
}

const StaffLocationMap = ({
  people,
  branches,
  visibleStaff,
  smooth,
  legs,
  showReadings,
  playhead,
  focus,
}: StaffLocationMapProps) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);
  const playheadLayerRef = useRef<L.LayerGroup | null>(null);
  const lastFitRef = useRef<string>('');

  // Create the map once.
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = L.map(containerRef.current, {
      zoomControl: true,
      attributionControl: true,
      // Many readings per person: draw the dots/lines on a canvas rather than
      // thousands of SVG nodes.
      preferCanvas: true,
    }).setView(FALLBACK_CENTER, 6);

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors',
    }).addTo(map);

    L.control.scale({ imperial: false }).addTo(map);
    layerRef.current = L.layerGroup().addTo(map);
    playheadLayerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;

    // Keep the map sized correctly when the page or window resizes.
    const observer =
      typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => map.invalidateSize()) : null;
    observer?.observe(containerRef.current);

    return () => {
      observer?.disconnect();
      map.remove();
      mapRef.current = null;
      layerRef.current = null;
      playheadLayerRef.current = null;
      lastFitRef.current = '';
    };
  }, []);

  // Rebuild layers when the day or a filter changes.
  useEffect(() => {
    const map = mapRef.current;
    const layers = layerRef.current;
    if (!map || !layers) return;

    layers.clearLayers();
    const bounds = L.latLngBounds([]);
    let hasAnyPoint = false;

    // Office point + building radius first, so trails draw on top.
    for (const branch of branches) {
      if (!Number.isFinite(branch.latitude) || !Number.isFinite(branch.longitude)) continue;
      const centre = L.latLng(branch.latitude, branch.longitude);
      hasAnyPoint = true;
      bounds.extend(centre);

      if (branch.radiusMeters != null && branch.radiusMeters > 0) {
        L.circle(centre, {
          radius: branch.radiusMeters,
          color: '#4f46e5',
          weight: 1.5,
          opacity: 0.6,
          fillColor: '#4f46e5',
          fillOpacity: 0.03,
          dashArray: '5 4',
          interactive: false,
        }).addTo(layers);
      }

      L.circleMarker(centre, {
        radius: 7,
        color: '#4f46e5',
        weight: 2,
        fillColor: '#ffffff',
        fillOpacity: 1,
      })
        .bindTooltip(escapeHtml(branch.name), { direction: 'top', offset: [0, -8] })
        .bindPopup(
          `<strong>${escapeHtml(branch.name)}</strong><br/>Office point${
            branch.radiusMeters != null
              ? ` · ${Math.round(branch.radiusMeters)} m office radius`
              : ''
          }`
        )
        .on('click', () => map.fitBounds(centre.toBounds(BRANCH_ZOOM_METERS), { maxZoom: 18 }))
        .addTo(layers);
    }

    for (const person of people) {
      if (!visibleStaff.has(person.staffId)) continue;
      const { timeline, color } = person;
      const personLegs = legs?.get(person.staffId);
      const name = escapeHtml(person.name);

      // Raw readings underneath everything else.
      if (showReadings) {
        for (const reading of timeline.readings) {
          hasAnyPoint = true;
          bounds.extend([reading.lat, reading.lng]);
          const acc = reading.accuracy == null ? '' : ` · ±${Math.round(reading.accuracy)} m`;
          const where =
            reading.inOffice == null
              ? ' · <span style="color:#6b7280">office status unclear (GPS accuracy)</span>'
              : reading.inOffice
                ? ' · <span style="color:#15803d">within office radius</span>'
                : ' · <span style="color:#b45309">outside office radius</span>';
          const note = reading.ignored
            ? `<br/><em>Not used for places or the street line: ${
                reading.ignored === 'inaccurate'
                  ? 'poor GPS accuracy'
                  : 'a one-off jump (GPS spike)'
              }.</em>`
            : '';
          L.circleMarker([reading.lat, reading.lng], {
            radius: reading.ignored ? 3 : 2.5,
            color: reading.ignored ? '#9ca3af' : color,
            weight: 1,
            opacity: reading.ignored ? 0.8 : 0.6,
            fillColor:
              reading.inOffice === false ? '#f59e0b' : reading.inOffice == null ? '#9ca3af' : color,
            fillOpacity: reading.ignored ? 0 : 0.5,
            dashArray: reading.ignored ? '2 2' : undefined,
          })
            .bindPopup(
              `<strong>${name}</strong><br/>Reading at ${escapeHtml(reading.time)}${acc}${where}${note}`
            )
            .addTo(layers);
        }
      }

      // Street mode: reading to reading in time order.
      for (const leg of personLegs ?? []) {
        if (leg.path.length < 2) continue;
        const when = `${formatClock(leg.startMinutes)}–${formatClock(leg.endMinutes)}`;
        if (leg.silence) {
          if (leg.distanceMeters < 50) continue;
          L.polyline(leg.path, { color: '#6b7280', weight: 2, opacity: 0.8, dashArray: '4 7' })
            .bindTooltip(
              `${name}: no readings ${when} (${formatDuration(
                leg.endMinutes - leg.startMinutes
              )}). ${
                leg.routed ? 'Shortest street route shown; the way they went was not recorded.' : ''
              }`,
              { sticky: true }
            )
            .addTo(layers);
          continue;
        }
        for (const point of leg.path) {
          hasAnyPoint = true;
          bounds.extend(point);
        }
        L.polyline(leg.path, {
          color: '#ffffff',
          weight: 7,
          opacity: 0.8,
          lineJoin: 'round',
          lineCap: 'round',
        }).addTo(layers);
        L.polyline(leg.path, {
          color,
          weight: 4,
          opacity: 0.95,
          lineJoin: 'round',
          lineCap: 'round',
        })
          .bindTooltip(
            `${name}: ${when} · ${formatDistance(leg.distanceMeters)}${
              leg.routed ? ' along streets' : ' (straight line: street route unavailable)'
            }`,
            { sticky: true }
          )
          .addTo(layers);
        if (leg.distanceMeters > 120) {
          for (const arrow of pointsAlong(leg.path, [0.5])) {
            L.marker(arrow.at, { icon: arrowIcon(color, arrow.angle), interactive: false }).addTo(
              layers
            );
          }
        }
      }

      for (const item of timeline.items) {
        if (item.kind === 'gap') {
          // Street mode draws silences as dashed legs above.
          if (personLegs) continue;
          if (item.distanceMeters < 50) continue;
          L.polyline([item.from, item.to], {
            color: '#6b7280',
            weight: 2,
            opacity: 0.8,
            dashArray: '4 7',
          })
            .bindTooltip(
              `${name}: no readings ${formatClock(item.startMinutes)}–${formatClock(
                item.endMinutes
              )} (${formatDuration(item.endMinutes - item.startMinutes)})`,
              { sticky: true }
            )
            .addTo(layers);
          continue;
        }

        if (item.kind === 'move') {
          // Street mode draws journeys reading to reading above.
          if (personLegs) continue;
          const line: LatLng[] =
            smooth && item.path.length >= 3
              ? smoothPoints(item.path.map(([lat, lng]) => ({ lat, lng })))
              : item.path;
          if (line.length < 2) continue;
          for (const point of line) {
            hasAnyPoint = true;
            bounds.extend(point);
          }
          const label = `${name}: travelled ${formatDistance(item.distanceMeters)}, ${formatClock(
            item.startMinutes
          )}–${formatClock(item.endMinutes)}`;
          // A white casing under the colour keeps the route readable over the
          // street map and over other people's trails.
          L.polyline(line, {
            color: '#ffffff',
            weight: 7,
            opacity: 0.8,
            lineJoin: 'round',
            lineCap: 'round',
          }).addTo(layers);
          L.polyline(line, {
            color,
            weight: 4,
            opacity: 0.95,
            lineJoin: 'round',
            lineCap: 'round',
          })
            .bindTooltip(label, { sticky: true })
            .addTo(layers);
          const fractions =
            item.distanceMeters > 600 ? [0.25, 0.5, 0.75] : item.distanceMeters > 60 ? [0.5] : [];
          for (const arrow of pointsAlong(line, fractions)) {
            L.marker(arrow.at, { icon: arrowIcon(color, arrow.angle), interactive: false }).addTo(
              layers
            );
          }
          continue;
        }

        // A place they stayed.
        hasAnyPoint = true;
        bounds.extend(item.center);
        const duration = formatDuration(item.endMinutes - item.startMinutes);
        const silent = item.silentMinutes
          ? `<br/>Includes ${formatDuration(item.silentMinutes)} with Phoenix closed or offline.`
          : '';
        const place = item.atOffice ? 'At the office' : 'Stop';
        L.circle(item.center, {
          radius: item.radius,
          color,
          weight: 1.5,
          opacity: 0.7,
          fillColor: color,
          fillOpacity: 0.15,
          interactive: false,
        }).addTo(layers);
        L.marker(item.center, { icon: placeIcon(color, String(item.number)), riseOnHover: true })
          .bindTooltip(
            `${name} · ${place} · ${formatClock(item.startMinutes)}–${formatClock(
              item.endMinutes
            )} (${duration})`,
            { direction: 'top', offset: [0, -12] }
          )
          .bindPopup(
            `<strong>${name}</strong><br/>Place ${item.number} · ${place}<br/>${formatClock(
              item.startMinutes
            )}–${formatClock(item.endMinutes)} · ${duration}<br/>${
              item.readings.length
            } reading${item.readings.length === 1 ? '' : 's'} within ${Math.round(
              item.radius
            )} m${silent}`
          )
          .addTo(layers);
      }
    }

    // Fit the view only when the underlying day changes, so ticking a person
    // on or off doesn't yank the map back to the start.
    const signature = [
      branches.map(b => b.id).join(','),
      people.map(p => `${p.staffId}:${p.timeline.readings.length}`).join(','),
    ].join('|');
    if (hasAnyPoint && bounds.isValid() && signature !== lastFitRef.current) {
      map.fitBounds(bounds, { padding: [32, 32], maxZoom: 17 });
      lastFitRef.current = signature;
    }
  }, [people, branches, visibleStaff, smooth, legs, showReadings]);

  // Where everyone was at the playhead time. Kept on its own layer so
  // scrubbing the time slider doesn't rebuild the whole map.
  useEffect(() => {
    const layer = playheadLayerRef.current;
    if (!layer) return;
    layer.clearLayers();
    if (playhead == null) return;
    for (const person of people) {
      if (!visibleStaff.has(person.staffId)) continue;
      const at = positionAt(person.timeline, playhead, legs?.get(person.staffId));
      if (!at) continue;
      L.circleMarker(at.position, {
        radius: 9,
        color: '#ffffff',
        weight: 3,
        fillColor: person.color,
        fillOpacity: 1,
      })
        .bindTooltip(
          `${escapeHtml(person.name)} · ${at.state === 'stay' ? 'stayed here' : 'on the move'}`,
          { permanent: true, direction: 'right', offset: [10, 0] }
        )
        .addTo(layer);
    }
  }, [playhead, people, visibleStaff, legs]);

  // Zoom to whatever the page asked for (a person, a branch, an area or
  // everything). Kept separate from the layer rebuild so clicking around
  // never resets the view the way a full re-render would.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !focus) return;

    if (focus.kind === 'all') {
      const bounds = L.latLngBounds([]);
      for (const person of people) {
        if (!visibleStaff.has(person.staffId)) continue;
        for (const point of personPoints(person)) bounds.extend(point);
      }
      for (const branch of branches) {
        if (Number.isFinite(branch.latitude) && Number.isFinite(branch.longitude)) {
          bounds.extend([branch.latitude, branch.longitude]);
        }
      }
      if (bounds.isValid()) map.fitBounds(bounds, { padding: [32, 32], maxZoom: 17 });
      return;
    }

    if (focus.kind === 'bounds') {
      if (!focus.points || focus.points.length === 0) return;
      const bounds = L.latLngBounds(focus.points);
      if (bounds.isValid()) map.fitBounds(bounds.pad(0.3), { padding: [32, 32], maxZoom: 18 });
      return;
    }

    if (focus.kind === 'branch' || focus.kind === 'point') {
      const branch = focus.kind === 'branch' ? branches.find(item => item.id === focus.id) : null;
      const coordinates = branch
        ? ([branch.latitude, branch.longitude] as LatLng)
        : focus.coordinates;
      if (!coordinates || !coordinates.every(Number.isFinite)) return;
      map.fitBounds(L.latLng(coordinates[0], coordinates[1]).toBounds(BRANCH_ZOOM_METERS), {
        maxZoom: 18,
      });
      return;
    }

    const person = people.find(item => item.staffId === focus.id);
    const points = person ? personPoints(person) : [];
    if (points.length > 0) {
      map.fitBounds(L.latLngBounds(points).pad(0.25), { padding: [28, 28], maxZoom: 17 });
    }
  }, [focus, people, branches, visibleStaff]);

  return (
    <div
      ref={containerRef}
      className="relative isolate z-0 h-[68vh] min-h-[460px] w-full rounded-lg border border-gray-200 bg-gray-100"
      role="region"
      aria-label="Map of staff locations"
    />
  );
};

export default StaffLocationMap;
