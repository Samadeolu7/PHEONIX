/**
 * Staff Location Map report.
 *
 * A map-first companion to HR → Staff Locations. For one day it turns each
 * staff member's office-hours readings into a timeline of places stayed and
 * journeys between them (utils/timeline.ts), drawn over each branch's office
 * point and building radius. Journeys follow the streets where the routing
 * service could match them (OSRM, best effort). A time slider shows where
 * everyone was at any moment, and plays the day back.
 *
 * Read-only and audit-only: it uses the same location-log endpoint (and
 * permission) as the table view and never affects attendance.
 */
import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeft,
  Building2,
  Crosshair,
  Footprints,
  Loader2,
  MapPin,
  Maximize2,
  Pause,
  Play,
  Table2,
  WifiOff,
} from 'lucide-react';
import { clockService } from '../../services/clockService';
import { localDateString } from '../../utils/geolocation';
import { parseMinutes } from '../../utils/trail';
import {
  buildDayTimeline,
  drawLegs,
  routeChains,
  formatClock,
  formatDistance,
  formatDuration,
  type DrawnLeg,
  type LatLng,
  type RouteChain,
  type TimelineItem,
} from '../../utils/timeline';
import StaffLocationMap, {
  type MapBranch,
  type MapFocus,
  type MapPerson,
} from '../../components/hr/StaffLocationMap';

// Red is left until late: the old start/end rings used it, and it reads as
// an alert on a map.
const PALETTE = [
  '#2563eb',
  '#059669',
  '#7c3aed',
  '#d97706',
  '#0891b2',
  '#be185d',
  '#4d7c0f',
  '#dc2626',
  '#9333ea',
  '#c2410c',
  '#0f766e',
  '#4338ca',
];

// Playback: minutes of the day advanced per tick, and the tick length.
const PLAY_STEP_MINUTES = 2;
const PLAY_TICK_MS = 120;

function itemPoints(item: TimelineItem): LatLng[] {
  if (item.kind === 'stay')
    return [item.center, ...item.readings.map(r => [r.lat, r.lng] as LatLng)];
  if (item.kind === 'move') return item.path;
  return [item.from, item.to];
}

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function initialDate(raw: string | null): string {
  if (raw && DATE_RE.test(raw)) return raw;
  return localDateString();
}

const hm = (minutes: number) =>
  minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`;

const StaffLocationMapPage = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const today = localDateString();
  const [date, setDate] = useState(() => initialDate(searchParams.get('date')));
  const [smooth, setSmooth] = useState(true);
  const [followStreets, setFollowStreets] = useState(true);
  const [showReadings, setShowReadings] = useState(true);
  const [hidden, setHidden] = useState<Set<number>>(new Set());
  const [focus, setFocus] = useState<MapFocus | null>(null);
  const [selectedStaff, setSelectedStaff] = useState<number | null>(null);
  const [playhead, setPlayhead] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);

  const { data, isLoading, error } = useQuery({
    queryKey: ['staff-location-map', date],
    queryFn: () => clockService.getLocationLog({ date }),
    retry: false,
  });

  const rows = data?.staff ?? [];
  const archived = Boolean(data?.archived);

  const people: MapPerson[] = useMemo(() => {
    if (!data) return [];
    return data.staff
      .filter(row => (row.readings?.length ?? 0) > 0)
      .map((row, index) => ({
        staffId: row.staff_id,
        name: row.name,
        color: PALETTE[index % PALETTE.length],
        timeline: buildDayTimeline(row.readings),
      }))
      .filter(person => person.timeline.readings.length > 0);
  }, [data]);

  // The reading-to-reading pairs to route along the streets, per person.
  const plannedChains = useMemo(() => {
    const byStaff = new Map<number, RouteChain[]>();
    for (const person of people) byStaff.set(person.staffId, routeChains(person.timeline));
    return byStaff;
  }, [people]);

  const chainRequest = useMemo(() => {
    const chains: { id: string; points: LatLng[] }[] = [];
    for (const [staffId, list] of plannedChains) {
      list.forEach((chain, index) =>
        chains.push({ id: `${staffId}:${index}`, points: chain.points })
      );
    }
    return chains;
  }, [plannedChains]);

  // Street routes are best effort and cached server-side; if this fails the
  // map falls back to fitted curves.
  const roadsQuery = useQuery({
    queryKey: ['staff-location-roads', date, chainRequest],
    queryFn: () => clockService.routeLocationLegs(chainRequest),
    enabled: followStreets && chainRequest.length > 0,
    retry: false,
    staleTime: 5 * 60_000,
  });

  // Street mode (routing on and answered): every person's legs, routed
  // where possible and straight where a leg couldn't be routed.
  const legsByStaff = useMemo(() => {
    if (!followStreets || !roadsQuery.data?.enabled) return undefined;
    const routed = new Map<string, (LatLng[] | null)[]>();
    for (const chain of roadsQuery.data.chains) routed.set(chain.id, chain.legs);
    const byStaff = new Map<number, DrawnLeg[]>();
    for (const [staffId, list] of plannedChains) {
      byStaff.set(
        staffId,
        drawLegs(
          list,
          list.map((_, index) => routed.get(`${staffId}:${index}`) ?? [])
        )
      );
    }
    return byStaff;
  }, [followStreets, roadsQuery.data, plannedChains]);

  // Distance moved: along the drawn street legs in street mode (silences
  // excluded, since that way was not recorded), else the timeline's journeys.
  const distanceOf = (person: MapPerson) => {
    const legs = legsByStaff?.get(person.staffId);
    if (!legs) return person.timeline.distanceMeters;
    return legs.reduce((sum, leg) => sum + (leg.silence ? 0 : leg.distanceMeters), 0);
  };

  // A new day starts with no playhead and the first person selected.
  const changeDate = (value: string) => {
    setDate(value);
    setPlayhead(null);
    setPlaying(false);
    setSelectedStaff(null);
  };

  const selected = people.find(person => person.staffId === selectedStaff) ?? people[0] ?? null;

  // The slider covers office hours, widened to any reading outside them.
  const [dayStart, dayEnd] = useMemo(() => {
    const starts = [parseMinutes(data?.office_hours?.start ?? '') ?? 8 * 60 + 30];
    const ends = [parseMinutes(data?.office_hours?.end ?? '') ?? 17 * 60 + 30];
    for (const person of people) {
      const readings = person.timeline.readings;
      starts.push(readings[0].minutes);
      ends.push(readings[readings.length - 1].minutes);
    }
    return [Math.min(...starts), Math.max(...ends)];
  }, [data?.office_hours, people]);

  // Playback stops by itself at the end of the day.
  const isPlaying = playing && (playhead ?? dayStart) < dayEnd;

  useEffect(() => {
    if (!isPlaying) return undefined;
    const timer = window.setInterval(() => {
      setPlayhead(current => Math.min(dayEnd, (current ?? dayStart) + PLAY_STEP_MINUTES));
    }, PLAY_TICK_MS);
    return () => window.clearInterval(timer);
  }, [isPlaying, dayStart, dayEnd]);

  const togglePlay = () => {
    if (isPlaying) {
      setPlaying(false);
      return;
    }
    if (playhead == null || playhead >= dayEnd) setPlayhead(dayStart);
    setPlaying(true);
  };

  const focusItem = (item: TimelineItem) => {
    setFocus(current => ({
      kind: 'bounds',
      points: itemPoints(item),
      nonce: (current?.nonce ?? 0) + 1,
    }));
    setPlaying(false);
    setPlayhead(item.startMinutes);
  };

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
    () =>
      new Set(people.filter(person => !hidden.has(person.staffId)).map(person => person.staffId)),
    [people, hidden]
  );

  const routingNote = !followStreets
    ? null
    : roadsQuery.data && !roadsQuery.data.enabled
      ? 'Street routing is switched off on the server, so the fitted curve is used instead.'
      : roadsQuery.isError
        ? 'Street routing is unavailable right now, so the fitted curve is used instead.'
        : roadsQuery.isFetching
          ? 'Finding streets…'
          : roadsQuery.data
            ? `Each reading is snapped to its nearest street and joined to the next by the shortest route (${roadsQuery.data.provider}).`
            : null;

  const toggleStaff = (staffId: number) =>
    setHidden(current => {
      const next = new Set(current);
      if (next.has(staffId)) next.delete(staffId);
      else next.add(staffId);
      return next;
    });

  // Picking a person shows their timeline below the map and zooms to their day.
  const selectStaff = (staffId: number) => {
    setSelectedStaff(staffId);
    setHidden(current => {
      if (!current.has(staffId)) return current;
      const next = new Set(current);
      next.delete(staffId);
      return next;
    });
    setFocus(current => ({ kind: 'staff', id: staffId, nonce: (current?.nonce ?? 0) + 1 }));
  };

  const focusAll = () => setFocus(current => ({ kind: 'all', nonce: (current?.nonce ?? 0) + 1 }));

  const seenRows = rows.filter(row => row.readings_count > 0);
  const totalReadings = rows.reduce((sum, row) => sum + row.readings_count, 0);
  const inOffice = rows.reduce((sum, row) => sum + row.in_office_count, 0);
  const away = rows.reduce((sum, row) => sum + row.away_count, 0);
  const travelled = people.reduce((sum, person) => sum + distanceOf(person), 0);
  const inOfficePct = inOffice + away > 0 ? Math.round((inOffice / (inOffice + away)) * 100) : null;

  const errText = (error as { message?: string } | null)?.message;
  const hasMapData = branches.length > 0 || people.length > 0;
  const selectedRow = selected ? rows.find(row => row.staff_id === selected.staffId) : undefined;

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
              onChange={event => changeDate(event.target.value || today)}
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
                  people={people}
                  branches={branches}
                  visibleStaff={visibleStaff}
                  smooth={smooth}
                  legs={legsByStaff}
                  showReadings={showReadings}
                  playhead={playhead}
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
              {people.length > 0 && (
                <div className="flex items-center gap-3 rounded-lg border bg-white px-3 py-2">
                  <button
                    type="button"
                    onClick={togglePlay}
                    className="inline-flex h-8 w-8 flex-none items-center justify-center rounded-full bg-blue-600 text-white hover:bg-blue-700"
                    aria-label={isPlaying ? 'Pause playback' : 'Play the day back'}
                  >
                    {isPlaying ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
                  </button>
                  <span className="w-12 flex-none text-sm font-semibold tabular-nums text-gray-900">
                    {playhead == null ? '--:--' : formatClock(playhead)}
                  </span>
                  <input
                    type="range"
                    min={dayStart}
                    max={dayEnd}
                    step={1}
                    value={playhead ?? dayStart}
                    onChange={event => {
                      setPlaying(false);
                      setPlayhead(Number(event.target.value));
                    }}
                    className="min-w-0 flex-1 accent-blue-600"
                    aria-label="Time of day"
                  />
                  <span className="hidden flex-none text-xs text-gray-500 sm:inline">
                    {formatClock(dayStart)}–{formatClock(dayEnd)}
                  </span>
                  {playhead != null && (
                    <button
                      type="button"
                      onClick={() => {
                        setPlaying(false);
                        setPlayhead(null);
                      }}
                      className="flex-none text-xs text-blue-600 hover:underline"
                    >
                      Clear
                    </button>
                  )}
                </div>
              )}

              {selected && (
                <div className="rounded-lg border bg-white p-4">
                  <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
                    <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
                      <span
                        className="h-3 w-3 flex-none rounded-full border border-white shadow"
                        style={{ backgroundColor: selected.color }}
                      />
                      {selected.name}&apos;s day
                    </h2>
                    <p className="text-xs text-gray-500">
                      {selectedRow?.clock_in
                        ? `Clocked in ${selectedRow.clock_in}`
                        : 'Not clocked in'}
                      {selectedRow?.clock_out ? ` · out ${selectedRow.clock_out}` : ''}
                      {' · '}
                      {formatDistance(distanceOf(selected))} travelled
                    </p>
                  </div>
                  {selected.timeline.items.length === 0 ? (
                    <p className="text-xs text-gray-500">
                      Every reading was ignored as inaccurate, so no places can be shown.
                    </p>
                  ) : (
                    <ol className="max-h-72 space-y-0.5 overflow-y-auto">
                      {selected.timeline.items.map((item, index) => {
                        const active =
                          playhead != null &&
                          playhead >= item.startMinutes &&
                          playhead <= item.endMinutes;
                        const when = `${formatClock(item.startMinutes)}–${formatClock(item.endMinutes)}`;
                        const duration = formatDuration(item.endMinutes - item.startMinutes);
                        return (
                          <li key={`${item.kind}-${item.startMinutes}-${index}`}>
                            <button
                              type="button"
                              onClick={() => focusItem(item)}
                              className={`flex w-full items-start gap-3 rounded px-2 py-1.5 text-left text-sm hover:bg-gray-50 ${
                                active ? 'bg-blue-50' : ''
                              }`}
                            >
                              <span className="mt-0.5 flex h-5 w-5 flex-none items-center justify-center">
                                {item.kind === 'stay' ? (
                                  <span
                                    className="flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-semibold text-white"
                                    style={{ backgroundColor: selected.color }}
                                  >
                                    {item.number}
                                  </span>
                                ) : item.kind === 'move' ? (
                                  <Footprints className="h-4 w-4 text-gray-500" />
                                ) : (
                                  <WifiOff className="h-4 w-4 text-gray-400" />
                                )}
                              </span>
                              <span className="min-w-0 flex-1">
                                <span className="block font-medium text-gray-900">
                                  {item.kind === 'stay' ? (
                                    item.atOffice ? (
                                      <span className="inline-flex items-center gap-1">
                                        <Building2 className="h-3.5 w-3.5 text-indigo-600" /> At the
                                        office
                                      </span>
                                    ) : (
                                      'Stopped away from the office'
                                    )
                                  ) : item.kind === 'move' ? (
                                    `Moved ${formatDistance(item.distanceMeters)}`
                                  ) : (
                                    <span className="text-gray-500">No readings</span>
                                  )}
                                </span>
                                <span className="block text-xs text-gray-500">
                                  {when} · {duration}
                                  {item.kind === 'stay' && item.silentMinutes > 0
                                    ? ` (Phoenix closed for ${formatDuration(item.silentMinutes)})`
                                    : ''}
                                  {item.kind === 'gap' && item.distanceMeters >= 50
                                    ? ` · reappeared ${formatDistance(item.distanceMeters)} away`
                                    : ''}
                                </span>
                              </span>
                            </button>
                          </li>
                        );
                      })}
                    </ol>
                  )}
                </div>
              )}

              <p className="text-xs text-gray-500">
                Numbered pins and shaded circles are places where someone stayed. With Follow
                streets on, each reading is snapped to its nearest street and joined to the next
                reading by the shortest road route, in time order; readings inside the same place
                aren&apos;t joined (that is a phone drifting at a desk). Dashed grey lines cross a
                silence of more than 10 minutes (Phoenix closed or offline): the way the person went
                wasn&apos;t recorded. Small dots are the raw readings; hollow grey dots were ignored
                as inaccurate or a one-off GPS jump. Readings are only taken while Phoenix is open,
                so the trail is only as complete as that.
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
                      {totalReadings - inOffice - away > 0 && (
                        <span className="block text-xs font-normal text-gray-500">
                          {totalReadings - inOffice - away} unclear (GPS too rough to tell)
                        </span>
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-gray-500">Distance moved</dt>
                    <dd className="text-lg font-semibold text-gray-900">
                      {people.length > 0 ? formatDistance(travelled) : '—'}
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
                  When enabled by your administrator, each reading is snapped to its nearest street
                  and joined to the next by the shortest road route.
                </p>
                {routingNote && <p className="mt-1 text-xs text-gray-500">{routingNote}</p>}
                <label className="mt-3 flex items-center gap-2 py-1 text-sm text-gray-700">
                  <input
                    type="checkbox"
                    checked={smooth}
                    onChange={event => setSmooth(event.target.checked)}
                  />
                  Smooth journeys when streets aren&apos;t available
                </label>
                <label className="mt-2 flex items-center gap-2 py-1 text-sm text-gray-700">
                  <input
                    type="checkbox"
                    checked={showReadings}
                    onChange={event => setShowReadings(event.target.checked)}
                  />
                  Show every raw reading
                </label>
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
                      onClick={() => setHidden(new Set(people.map(person => person.staffId)))}
                    >
                      None
                    </button>
                  </div>
                </div>
                {people.length === 0 ? (
                  <p className="text-xs text-gray-500">
                    {archived ? 'Detailed trails have expired for this day.' : 'No readings.'}
                  </p>
                ) : (
                  <ul className="max-h-80 space-y-1 overflow-y-auto">
                    {people.map(person => {
                      const enabled = !hidden.has(person.staffId);
                      const isSelected = selected?.staffId === person.staffId;
                      const places = person.timeline.items.filter(
                        item => item.kind === 'stay'
                      ).length;
                      return (
                        <li key={person.staffId}>
                          <div
                            className={`flex items-center gap-1 rounded px-1.5 py-1 hover:bg-gray-50 ${
                              enabled ? '' : 'opacity-50'
                            } ${isSelected ? 'bg-blue-50' : ''}`}
                          >
                            <input
                              type="checkbox"
                              checked={enabled}
                              onChange={() => toggleStaff(person.staffId)}
                              aria-label={`Show ${person.name}'s trail`}
                            />
                            <span
                              className="h-3 w-3 flex-none rounded-full border border-white shadow"
                              style={{ backgroundColor: person.color }}
                            />
                            <button
                              type="button"
                              onClick={() => selectStaff(person.staffId)}
                              title={`Show ${person.name}'s day`}
                              className="flex min-w-0 flex-1 items-center gap-1 text-left text-sm text-gray-800 hover:text-blue-700"
                            >
                              <span className="min-w-0 flex-1">
                                <span className="block truncate">{person.name}</span>
                                <span className="block text-xs text-gray-500">
                                  {places} place{places === 1 ? '' : 's'} ·{' '}
                                  {formatDistance(distanceOf(person))} ·{' '}
                                  {person.timeline.readings.length} readings
                                </span>
                              </span>
                              <Crosshair className="h-3.5 w-3.5 flex-none text-gray-400" />
                            </button>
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
