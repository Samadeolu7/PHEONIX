/**
 * Staff Location Map report.
 *
 * A map-first companion to HR → Staff Locations. For one day it plots every
 * staff member's office-hours readings as a trail, with each branch's office
 * point and clock-in radius underneath. Trails are snapped to the street
 * network where possible (a small OSRM routing service, best effort), split
 * at silences, and otherwise smoothed by utils/trail.ts.
 *
 * Read-only and audit-only: it uses the same location-log endpoint (and
 * permission) as the table view and never affects attendance.
 */
import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, Crosshair, Loader2, MapPin, Maximize2, Table2 } from 'lucide-react';
import { clockService } from '../../services/clockService';
import { localDateString } from '../../utils/geolocation';
import { buildTrailSegments, trailDistanceMeters, type RoadRun } from '../../utils/trail';
import StaffLocationMap, {
  type MapBranch,
  type MapFocus,
  type MapTrail,
} from '../../components/hr/StaffLocationMap';

const PALETTE = [
  '#2563eb',
  '#dc2626',
  '#059669',
  '#d97706',
  '#7c3aed',
  '#0891b2',
  '#be185d',
  '#4d7c0f',
  '#9333ea',
  '#c2410c',
  '#0f766e',
  '#4338ca',
];

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function initialDate(raw: string | null): string {
  if (raw && DATE_RE.test(raw)) return raw;
  return localDateString();
}

const fmtDistance = (metres: number) =>
  metres >= 1000 ? `${(metres / 1000).toFixed(1)} km` : `${Math.round(metres)} m`;

const hm = (minutes: number) =>
  minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`;

const StaffLocationMapPage = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const today = localDateString();
  const [date, setDate] = useState(() => initialDate(searchParams.get('date')));
  const [smooth, setSmooth] = useState(true);
  const [followStreets, setFollowStreets] = useState(true);
  const [hidden, setHidden] = useState<Set<number>>(new Set());
  const [focus, setFocus] = useState<MapFocus | null>(null);

  const { data, isLoading, error } = useQuery({
    queryKey: ['staff-location-map', date],
    queryFn: () => clockService.getLocationLog({ date }),
    retry: false,
  });

  // Street-following trails are best effort and cached server-side, so this
  // can fail or come back empty without breaking the map.
  const roadsQuery = useQuery({
    queryKey: ['staff-location-roads', date],
    queryFn: () => clockService.getLocationRoads({ date }),
    enabled: followStreets,
    retry: false,
    staleTime: 5 * 60_000,
  });

  const rows = data?.staff ?? [];
  const archived = Boolean(data?.archived);

  const trails: MapTrail[] = useMemo(() => {
    if (!data) return [];
    return data.staff
      .filter(row => (row.readings?.length ?? 0) > 0)
      .map((row, index) => ({
        staffId: row.staff_id,
        name: row.name,
        color: PALETTE[index % PALETTE.length],
        segments: buildTrailSegments(row.readings, { gapMinutes: 10 }),
      }))
      .filter(trail => trail.segments.length > 0);
  }, [data]);

  const branches: MapBranch[] = useMemo(() => {
    if (!data?.branches) return [];
    return data.branches
      .map(branch => ({
        id: branch.id,
        name: branch.name,
        latitude: Number(branch.latitude),
        longitude: Number(branch.longitude),
        radiusMeters: branch.attendance_radius_meters,
      }))
      .filter(branch => Number.isFinite(branch.latitude) && Number.isFinite(branch.longitude));
  }, [data]);

  // Start at the active branch; when the report covers all branches, start at
  // the first office and let the user choose another from the office list.
  useEffect(() => {
    if (focus || branches.length === 0) return;
    const activeBranch = branches.find(branch => branch.id === data?.branch?.id);
    setFocus({ kind: 'branch', id: activeBranch?.id ?? branches[0].id, nonce: 0 });
  }, [focus, branches, data?.branch?.id]);

  const visibleStaff = useMemo(
    () => new Set(trails.filter(trail => !hidden.has(trail.staffId)).map(trail => trail.staffId)),
    [trails, hidden]
  );

  const roadsByStaff = useMemo(() => {
    const byStaff = new Map<number, RoadRun[]>();
    for (const entry of roadsQuery.data?.staff ?? []) byStaff.set(entry.staff_id, entry.runs);
    return byStaff;
  }, [roadsQuery.data]);

  const routingNote = !followStreets
    ? null
    : roadsQuery.data && !roadsQuery.data.enabled
      ? 'Street routing is switched off on the server, so the fitted curve is used instead.'
      : roadsQuery.isError
        ? 'Street routing is unavailable right now, so the fitted curve is used instead.'
        : roadsQuery.isFetching
          ? 'Finding streets…'
          : roadsQuery.data
            ? `Routes follow ${roadsQuery.data.provider} streets where they could be matched.`
            : null;

  const toggleStaff = (staffId: number) =>
    setHidden(current => {
      const next = new Set(current);
      if (next.has(staffId)) next.delete(staffId);
      else next.add(staffId);
      return next;
    });

  const focusStaffBranch = (staffId: number) => {
    const row = rows.find(item => item.staff_id === staffId);
    const branchName = (
      row?.branch_name || row?.readings.find(reading => reading.branch_name)?.branch_name
    )?.trim().toLowerCase();
    const branch = branchName
      ? branches.find(item => item.name.trim().toLowerCase() === branchName)
      : undefined;
    const reading = row?.readings.find(item => item.in_office === true) ?? row?.readings[0];
    const coordinates = reading
      ? [Number(reading.latitude), Number(reading.longitude)] as [number, number]
      : undefined;
    setFocus(current => ({
      kind: branch ? 'branch' : coordinates?.every(Number.isFinite) ? 'point' : 'staff',
      id: branch ? branch.id : staffId,
      coordinates: !branch && coordinates?.every(Number.isFinite) ? coordinates : undefined,
      nonce: (current?.nonce ?? 0) + 1,
    }));
  };

  const focusAll = () =>
    setFocus(current => ({ kind: 'all', nonce: (current?.nonce ?? 0) + 1 }));

  const seenRows = rows.filter(row => row.readings_count > 0);
  const totalReadings = rows.reduce((sum, row) => sum + row.readings_count, 0);
  const inOffice = rows.reduce((sum, row) => sum + row.in_office_count, 0);
  const away = rows.reduce((sum, row) => sum + row.away_count, 0);
  const travelled = trails.reduce((sum, trail) => sum + trailDistanceMeters(trail.segments), 0);
  const inOfficePct = inOffice + away > 0 ? Math.round((inOffice / (inOffice + away)) * 100) : null;

  const errText = (error as { message?: string } | null)?.message;
  const hasMapData = branches.length > 0 || trails.length > 0;

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="mx-auto max-w-7xl px-4 py-4 sm:px-6 sm:py-8 lg:px-8">
        <div className="mb-6 flex flex-wrap items-center gap-4">
          <button
            onClick={() => navigate(-1)}
            className="rounded-lg p-2 hover:bg-gray-100"
            aria-label="Back"
          >
            <ArrowLeft className="h-5 w-5" />
          </button>
          <div className="min-w-0 flex-1">
            <h1 className="text-xl font-bold text-gray-900 sm:text-2xl">Staff Location Map</h1>
            <p className="text-sm text-gray-600">
              Where staff were during office hours
              {data?.office_hours ? ` (${data.office_hours.start}–${data.office_hours.end})` : ''}
              {data?.branch ? ` · ${data.branch.name}` : ' · all branches'}. Read-only; it
              doesn&apos;t affect attendance.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="date"
              value={date}
              max={today}
              onChange={event => setDate(event.target.value || today)}
              className="rounded-lg border border-gray-300 px-3 py-2 text-sm"
              aria-label="Date"
            />
            <Link
              to={`/hr/attendance/locations${date === today ? '' : `?date=${date}`}`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
            >
              <Table2 className="h-4 w-4" /> Table view
            </Link>
          </div>
        </div>

        {archived && (
          <p className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
            Detailed readings are kept for {data?.retention_days ?? 183} days. This day is older, so
            each person&apos;s daily summary is shown instead and trails can&apos;t be drawn. Branch
            office points are still shown on the map.
          </p>
        )}

        {isLoading ? (
          <div className="flex justify-center py-16">
            <Loader2 className="h-6 w-6 animate-spin text-gray-400" />
          </div>
        ) : errText ? (
          <p className="rounded-lg border bg-white p-6 text-center text-sm text-red-700">
            {errText}
          </p>
        ) : (
          <div className="grid gap-4 lg:grid-cols-4">
            <div className="space-y-4 lg:col-span-3">
              {hasMapData ? (
                <StaffLocationMap
                  trails={trails}
                  branches={branches}
                  visibleStaff={visibleStaff}
                  smooth={smooth}
                  followStreets={followStreets}
                  roads={roadsByStaff}
                  focus={focus}
                />
              ) : (
                <div className="flex h-[68vh] min-h-[460px] items-center justify-center rounded-lg border bg-white p-6 text-center text-sm text-gray-500">
                  <div>
                    <MapPin className="mx-auto mb-2 h-8 w-8 text-gray-300" />
                    No location readings or branch office points to map for this day.
                  </div>
                </div>
              )}
              <p className="text-xs text-gray-500">
                Every actual reading is shown as a dot. Routes follow the streets where
                OpenStreetMap routing could match them; otherwise the fitted curve passes through
                each reading. Lines are broken where there was no reading for more than 10 minutes,
                so they don&apos;t invent travel while Phoenix was closed or offline. Amber dots
                were taken away from the office; green ring = first reading of a run, red ring =
                last.
              </p>
            </div>

            <aside className="space-y-4">
              <div className="rounded-lg border bg-white p-4">
                <h2 className="mb-3 text-sm font-semibold text-gray-900">Day at a glance</h2>
                <dl className="grid grid-cols-2 gap-3 text-sm">
                  <div>
                    <dt className="text-xs text-gray-500">Staff seen</dt>
                    <dd className="text-lg font-semibold text-gray-900">
                      {seenRows.length}
                      <span className="ml-1 text-xs font-normal text-gray-500">
                        / {rows.length}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-gray-500">Readings</dt>
                    <dd className="text-lg font-semibold text-gray-900">{totalReadings}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-gray-500">In office</dt>
                    <dd className="text-lg font-semibold text-green-700">
                      {inOfficePct == null ? '—' : `${inOfficePct}%`}
                      <span className="ml-1 text-xs font-normal text-gray-500">
                        {inOffice} of {inOffice + away}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-gray-500">Trail length</dt>
                    <dd className="text-lg font-semibold text-gray-900">
                      {travelled > 0 ? fmtDistance(travelled) : '—'}
                    </dd>
                  </div>
                </dl>
                {archived && (
                  <p className="mt-3 border-t pt-3 text-xs text-gray-500">
                    In office{' '}
                    {hm(seenRows.reduce((n, r) => n + (r.summary?.in_office_minutes ?? 0), 0))}
                    {' · '}away{' '}
                    {hm(seenRows.reduce((n, r) => n + (r.summary?.away_minutes ?? 0), 0))} (from
                    daily summaries)
                  </p>
                )}
              </div>

              <div className="rounded-lg border bg-white p-4">
                <h2 className="mb-2 text-sm font-semibold text-gray-900">Display</h2>
                <button
                  type="button"
                  onClick={focusAll}
                  className="mb-2 inline-flex items-center gap-1.5 rounded border border-gray-300 px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50"
                >
                  <Maximize2 className="h-3.5 w-3.5" /> Show all branches
                </button>
                <label className="flex items-center gap-2 py-1 text-sm text-gray-700">
                  <input
                    type="checkbox"
                    checked={followStreets}
                    onChange={event => setFollowStreets(event.target.checked)}
                  />
                  Follow streets
                </label>
                <p className="mt-1 text-xs text-gray-500">
                  When enabled by your administrator, matches GPS traces to the road network.
                  Every actual reading is still shown as a dot.
                </p>
                {routingNote && <p className="mt-1 text-xs text-gray-500">{routingNote}</p>}
                <label className="mt-3 flex items-center gap-2 py-1 text-sm text-gray-700">
                  <input
                    type="checkbox"
                    checked={smooth}
                    onChange={event => setSmooth(event.target.checked)}
                  />
                  Fit a smooth curve when streets aren&apos;t available
                </label>
                <p className="mt-1 text-xs text-gray-500">
                  The curve passes through every actual reading; turn it off to join the same points
                  with straight lines.
                </p>
              </div>

              {branches.length > 0 && (
                <div className="rounded-lg border bg-white p-4">
                  <h2 className="mb-2 text-sm font-semibold text-gray-900">Offices</h2>
                  <ul className="max-h-48 space-y-1 overflow-y-auto">
                    {branches.map(branch => (
                      <li key={branch.id}>
                        <button
                          type="button"
                          onClick={() =>
                            setFocus(current => ({
                              kind: 'branch',
                              id: branch.id,
                              nonce: (current?.nonce ?? 0) + 1,
                            }))
                          }
                          className="flex w-full items-center gap-2 rounded px-1.5 py-1 text-left text-sm text-gray-700 hover:bg-gray-50"
                        >
                          <MapPin className="h-4 w-4 flex-none text-indigo-600" />
                          <span className="truncate">{branch.name}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="rounded-lg border bg-white p-4">
                <div className="mb-2 flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-gray-900">Staff</h2>
                  <div className="flex gap-2 text-xs">
                    <button
                      className="text-blue-600 hover:underline"
                      onClick={() => setHidden(new Set())}
                    >
                      All
                    </button>
                    <button
                      className="text-blue-600 hover:underline"
                      onClick={() => setHidden(new Set(trails.map(trail => trail.staffId)))}
                    >
                      None
                    </button>
                  </div>
                </div>
                {trails.length === 0 ? (
                  <p className="text-xs text-gray-500">
                    {archived ? 'Detailed trails have expired for this day.' : 'No readings.'}
                  </p>
                ) : (
                  <ul className="max-h-80 space-y-1 overflow-y-auto">
                    {trails.map(trail => {
                      const row = rows.find(item => item.staff_id === trail.staffId);
                      const enabled = !hidden.has(trail.staffId);
                      return (
                        <li key={trail.staffId}>
                          <div
                            className={`flex items-center gap-1 rounded px-1.5 py-1 hover:bg-gray-50 ${
                              enabled ? '' : 'opacity-50'
                            }`}
                          >
                            <input
                              type="checkbox"
                              checked={enabled}
                              onChange={() => toggleStaff(trail.staffId)}
                              aria-label={`Show ${trail.name}'s trail`}
                            />
                            <span
                              className="h-3 w-3 flex-none rounded-full border border-white shadow"
                              style={{ backgroundColor: trail.color }}
                            />
                            <button
                              type="button"
                              onClick={() => focusStaffBranch(trail.staffId)}
                              title={`Zoom to ${row?.branch_name || 'office'} for ${trail.name}`}
                              className="flex min-w-0 flex-1 items-center gap-1 text-left text-sm text-gray-800 hover:text-blue-700"
                            >
                              <span className="min-w-0 flex-1 truncate">{trail.name}</span>
                              <Crosshair className="h-3.5 w-3.5 flex-none text-gray-400" />
                            </button>
                            <span className="flex-none text-xs text-gray-500">
                              {row?.readings_count ?? 0}
                            </span>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </aside>
          </div>
        )}
      </div>
    </div>
  );
};

export default StaffLocationMapPage;
