/**
 * Leaflet map for the Staff Locations map report.
 *
 * Deliberately uses Leaflet directly rather than a React wrapper: the map is
 * created once and its layers are rebuilt when the day or filters change, so
 * panning/zooming is never reset by a React re-render.
 *
 * Each staff member's day is drawn as one or more trail segments (runs of
 * readings with no long silence between them). Where the routing service
 * could match a run to the street network it is drawn along the roads;
 * otherwise utils/trail.ts fits a curve through the readings. The branch
 * office point and its clock-in radius are drawn underneath.
 */
import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import type { RoadRun, TrailSegment } from '../../utils/trail';
import { isStationarySegment, segmentPolylines } from '../../utils/trail';

export interface MapTrail {
  staffId: number;
  name: string;
  /** Line/dot colour for this person. */
  color: string;
  segments: TrailSegment[];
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
  /** What to zoom to: a person's trail, an office, a point, or everything. */
  kind: 'staff' | 'branch' | 'point' | 'all';
  /** Staff or branch id for 'staff' / 'branch'. */
  id?: number;
  /** Used when a staff member has readings but no matching office record. */
  coordinates?: [number, number];
  /** Changes on every click so clicking the same target again re-centres. */
  nonce: number;
}

interface StaffLocationMapProps {
  trails: MapTrail[];
  branches: MapBranch[];
  /** Staff ids currently ticked in the page's legend. */
  visibleStaff: Set<number>;
  /**
   * Use the fitted curve; otherwise join the readings with straight lines.
   * Either way every actual reading is drawn as a dot.
   */
  smooth: boolean;
  /** Street runs per staff id, from the routing service (best effort). */
  roads?: Map<number, RoadRun[]>;
  /** When true, prefer a street path for any run the service could route. */
  followStreets: boolean;
  /** Zoom to this target when it changes (clicking a person or branch). */
  focus?: MapFocus | null;
}

// Fallback view: Nigeria, where the offices are. Only used when there is
// nothing to fit the map to.
const FALLBACK_CENTER: [number, number] = [9.082, 8.6753];

// Clicking a branch zooms to a box this wide (in metres) around its office
// point, rather than the whole clock-in radius, so the streets and the
// readings nearby are actually legible.
const BRANCH_ZOOM_METERS = 300;

function boundsForTrail(trail: MapTrail, padding = 0.25): L.LatLngBounds | null {
  const points = trail.segments.flatMap(segment =>
    segment.points.map(point => [point.lat, point.lng] as [number, number])
  );
  if (points.length === 0) return null;
  return L.latLngBounds(points).pad(padding);
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function popupHtml(name: string, time: string, inOffice: boolean | null, accuracy: number | null) {
  const where =
    inOffice == null
      ? 'Office distance unknown'
      : inOffice
        ? '<span style="color:#15803d">In office</span>'
        : '<span style="color:#b45309">Away from office</span>';
  const acc = accuracy == null ? '' : ` · ±${Math.round(accuracy)} m`;
  return `<strong>${escapeHtml(name)}</strong><br/>${escapeHtml(time)} · ${where}${acc}`;
}

const StaffLocationMap = ({
  trails,
  branches,
  visibleStaff,
  smooth,
  roads,
  followStreets,
  focus,
}: StaffLocationMapProps) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);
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

    // Office point + clock-in radius first, so trails draw on top.
    for (const branch of branches) {
      const centre = L.latLng(branch.latitude, branch.longitude);
      if (!centre || !Number.isFinite(branch.latitude) || !Number.isFinite(branch.longitude)) {
        continue;
      }
      hasAnyPoint = true;
      bounds.extend(centre);

      if (branch.radiusMeters != null && branch.radiusMeters > 0) {
        L.circle(centre, {
          radius: branch.radiusMeters,
          color: '#4f46e5',
          weight: 1.5,
          opacity: 0.8,
          fillColor: '#4f46e5',
          fillOpacity: 0.06,
          dashArray: '5 4',
        })
          .bindPopup(
            `<strong>${escapeHtml(branch.name)}</strong><br/>Clock-in radius: ${Math.round(
              branch.radiusMeters
            )} m`
          )
          .on('click', () =>
            map.fitBounds(centre.toBounds(BRANCH_ZOOM_METERS), { maxZoom: 18 })
          )
          .addTo(layers);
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
            branch.radiusMeters != null ? ` · ${Math.round(branch.radiusMeters)} m radius` : ''
          }`
        )
        // Tapping the office point zooms in on it, so the map only has to be
        // dragged for a specific look, never to find a branch.
        .on('click', () =>
          map.fitBounds(centre.toBounds(BRANCH_ZOOM_METERS), { maxZoom: 18 })
        )
        .addTo(layers);
    }

    for (const trail of trails) {
      if (!visibleStaff.has(trail.staffId)) continue;

      // The routing service returns street paths for the day. A segment with a
      // matching street path is drawn along the roads; any segment it could
      // not match keeps the fitted curve, so no part of a trail disappears.
      // The actual readings are always drawn below, so the real data stays.
      const roadRuns = followStreets && roads ? roads.get(trail.staffId) : undefined;

      for (const segment of trail.segments) {
        for (const line of segmentPolylines(segment, { smooth, roads: roadRuns })) {
          if (line.length < 2) continue;
          for (const point of line) {
            hasAnyPoint = true;
            bounds.extend(point);
          }
          // A white casing under the colour keeps the route readable over the
          // street map and over other people's trails.
          L.polyline(line, {
            color: '#ffffff',
            weight: 6,
            opacity: 0.5,
            lineJoin: 'round',
            lineCap: 'round',
          }).addTo(layers);
          L.polyline(line, {
            color: trail.color,
            weight: 3.5,
            opacity: 0.9,
            lineJoin: 'round',
            lineCap: 'round',
          }).addTo(layers);
        }

        const first = segment.points[0];
        const last = segment.points[segment.points.length - 1];
        for (const point of segment.points) {
          hasAnyPoint = true;
          bounds.extend([point.lat, point.lng]);
          // Every actual reading is drawn, so the curve can always be checked
          // against the real data. Amber marks a reading taken away from the
          // office; the staff colour means in office (or office distance
          // unknown).
          L.circleMarker([point.lat, point.lng], {
            radius: point === first || point === last ? 4 : 2.5,
            color: trail.color,
            weight: 1,
            fillColor: point.inOffice === false ? '#f59e0b' : trail.color,
            fillOpacity: 0.9,
          })
            .bindPopup(popupHtml(trail.name, point.time, point.inOffice, point.accuracy))
            .addTo(layers);
        }

        // Start/end rings are useful for a journey, but misleading for GPS
        // drift while every reading stays inside the office radius.
        if (!isStationarySegment(segment)) {
          L.circleMarker([first.lat, first.lng], {
            radius: 5,
            color: '#15803d',
            weight: 2,
            fillColor: '#ffffff',
            fillOpacity: 1,
          })
            .bindTooltip(`Start · ${first.time}`, { direction: 'top', offset: [0, -6] })
            .addTo(layers);
          L.circleMarker([last.lat, last.lng], {
            radius: 5,
            color: '#b91c1c',
            weight: 2,
            fillColor: '#ffffff',
            fillOpacity: 1,
          })
            .bindTooltip(`End · ${last.time}`, { direction: 'top', offset: [0, -6] })
            .addTo(layers);
        }
      }
    }

    // Fit the view only when the underlying day changes, so ticking a person
    // on or off doesn't yank the map back to the start.
    const signature = [
      branches.map(b => b.id).join(','),
      trails
        .map(t => `${t.staffId}:${t.segments.reduce((n, s) => n + s.points.length, 0)}`)
        .join(','),
    ].join('|');
    if (hasAnyPoint && bounds.isValid() && signature !== lastFitRef.current) {
      map.fitBounds(bounds, { padding: [32, 32], maxZoom: 16 });
      lastFitRef.current = signature;
    }
  }, [trails, branches, visibleStaff, smooth, roads, followStreets]);

  // Zoom to whatever the page asked for (a person, a branch, or everything).
  // Kept separate from the layer rebuild so clicking around never resets the
  // view the way a full re-render would.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !focus) return;

    if (focus.kind === 'all') {
      const bounds = L.latLngBounds([]);
      for (const trail of trails) {
        if (!visibleStaff.has(trail.staffId)) continue;
        const trailBounds = boundsForTrail(trail);
        if (trailBounds) bounds.extend(trailBounds);
      }
      for (const branch of branches) {
        if (Number.isFinite(branch.latitude) && Number.isFinite(branch.longitude)) {
          bounds.extend([branch.latitude, branch.longitude]);
        }
      }
      if (bounds.isValid()) map.fitBounds(bounds, { padding: [32, 32], maxZoom: 16 });
      return;
    }

    if (focus.kind === 'branch' || focus.kind === 'point') {
      const branch = focus.kind === 'branch' ? branches.find(item => item.id === focus.id) : null;
      const coordinates = branch
        ? [branch.latitude, branch.longitude] as [number, number]
        : focus.coordinates;
      if (!coordinates || !coordinates.every(Number.isFinite)) return;
      const centre = L.latLng(coordinates[0], coordinates[1]);
      map.fitBounds(centre.toBounds(BRANCH_ZOOM_METERS), { maxZoom: 18 });
      return;
    }

    const trail = trails.find(item => item.staffId === focus.id);
    const bounds = trail ? boundsForTrail(trail) : null;
    if (bounds) map.fitBounds(bounds, { padding: [28, 28], maxZoom: 17 });
  }, [focus, trails, branches, visibleStaff]);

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
