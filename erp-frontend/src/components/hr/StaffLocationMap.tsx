/**
 * Leaflet map for the Staff Locations map report.
 *
 * Deliberately uses Leaflet directly rather than a React wrapper: the map is
 * created once and its layers are rebuilt when the day or filters change, so
 * panning/zooming is never reset by a React re-render.
 *
 * Each staff member's day is drawn as one or more trail segments (runs of
 * readings with no long silence between them), smoothed by utils/trail.ts.
 * The branch office point and its clock-in radius are drawn underneath.
 */
import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import type { TrailSegment } from '../../utils/trail';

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
}

// Fallback view: Nigeria, where the offices are. Only used when there is
// nothing to fit the map to.
const FALLBACK_CENTER: [number, number] = [9.082, 8.6753];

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

const StaffLocationMap = ({ trails, branches, visibleStaff, smooth }: StaffLocationMapProps) => {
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
        .addTo(layers);
    }

    for (const trail of trails) {
      if (!visibleStaff.has(trail.staffId)) continue;

      for (const segment of trail.segments) {
        const line = smooth
          ? segment.path
          : segment.points.map(p => [p.lat, p.lng] as [number, number]);
        if (line.length >= 2) {
          L.polyline(line, {
            color: trail.color,
            weight: 3,
            opacity: 0.85,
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

        // Mark where the run started and ended.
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
  }, [trails, branches, visibleStaff, smooth]);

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
