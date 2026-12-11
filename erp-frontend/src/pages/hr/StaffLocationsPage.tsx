import React, { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../../contexts/ToastContext';
import { ArrowLeft, ChevronDown, ChevronRight, ExternalLink, Loader2, MapPin } from 'lucide-react';
import {
  clockService,
  StaffLocationGap,
  StaffLocationRow,
  StaffTrackingEventRow,
  StaffLocationExemption,
  WeakGpsClockIn,
} from '../../services/clockService';
import { localDateString } from '../../utils/geolocation';

const InOffice: React.FC<{ value: boolean | null }> = ({ value }) =>
  value == null ? (
    <span className="text-gray-400">—</span>
  ) : value ? (
    <span className="rounded bg-green-100 px-1.5 py-0.5 text-xs font-medium text-green-800">
      In office
    </span>
  ) : (
    <span className="rounded bg-amber-100 px-1.5 py-0.5 text-xs font-medium text-amber-800">
      Away
    </span>
  );

const GapNote: React.FC<{ gap: StaffLocationGap }> = ({ gap }) => (
  <span className={gap.intentional ? 'font-medium text-red-700' : 'text-gray-600'}>
    {gap.from}–{gap.ongoing ? 'now' : gap.to} ({gap.minutes} min): {gap.label}
  </span>
);

/** One line of the condensed app activity. */
interface ActivityItem {
  from: string;
  to: string;
  label: string;
  detail?: string;
  count: number;
}

const minutes = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number);
  return h * 60 + m;
};

/**
 * Condenses the raw event list: "in the background" followed by "back in
 * Phoenix" within a few minutes becomes "in and out of Phoenix", and
 * repeats of the same thing in a row become one line with a count.
 */
function condenseActivity(events: StaffTrackingEventRow[]): ActivityItem[] {
  const steps: ActivityItem[] = [];
  for (let i = 0; i < events.length; i++) {
    const e = events[i];
    const next = events[i + 1];
    if (
      e.event === 'backgrounded' &&
      next?.event === 'returned' &&
      minutes(next.time) - minutes(e.time) <= 5
    ) {
      steps.push({ from: e.time, to: next.time, label: 'in and out of Phoenix', count: 1 });
      i++;
      continue;
    }
    steps.push({
      from: e.time,
      to: e.time,
      label: e.label.charAt(0).toLowerCase() + e.label.slice(1),
      detail: e.detail || undefined,
      count: 1,
    });
  }
  const out: ActivityItem[] = [];
  for (const st of steps) {
    const last = out[out.length - 1];
    if (last && last.label === st.label && last.detail === st.detail) {
      last.to = st.to;
      last.count += 1;
    } else {
      out.push({ ...st });
    }
  }
  return out;
}

/**
 * Director / admin: let one person off the location and install screens
 * (e.g. a phone that genuinely can't share location), until a date or until
 * removed. Their readings are still logged if their phone sends any.
 */
const ExemptionDialog: React.FC<{
  row: StaffLocationRow;
  onClose: () => void;
  onSaved: () => void;
}> = ({ row, onClose, onSaved }) => {
  const { success, error: showError } = useToast();
  const current: StaffLocationExemption | null | undefined = row.location_exempt;
  const [until, setUntil] = useState(current?.until || '');
  const [reason, setReason] = useState(current?.reason || '');
  const [busy, setBusy] = useState(false);

  const save = async (exempt: boolean) => {
    setBusy(true);
    try {
      await clockService.setLocationExemption({
        staff_id: row.staff_id,
        exempt,
        until: until || null,
        reason,
      });
      success(exempt ? `${row.name} is exempt.` : `${row.name}'s exemption has ended.`);
      onSaved();
    } catch (e) {
      showError((e as { message?: string })?.message || 'Could not save.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="exempt-title"
      className="fixed inset-0 z-[9500] flex items-center justify-center bg-gray-900/60 p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md rounded-xl bg-white p-5 shadow-2xl"
        onClick={e => e.stopPropagation()}
      >
        <h2 id="exempt-title" className="text-lg font-semibold text-gray-900">
          Exempt {row.name}
        </h2>
        <p className="mt-1 text-sm text-gray-600">
          They won&apos;t be stopped by the &quot;Turn on location&quot; or &quot;Install
          Phoenix&quot; screens. Their location is still logged if their phone shares it, and
          clocking in still needs them to be at the office (or HR can clock them in).
        </p>
        <label className="mt-4 block text-sm font-medium text-gray-700">
          Until (last day)
          <input
            type="date"
            value={until}
            min={localDateString()}
            onChange={e => setUntil(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-gray-300 px-3 py-2 text-sm"
          />
          <span className="text-xs font-normal text-gray-500">
            Leave empty to keep it until you remove it.
          </span>
        </label>
        <label className="mt-3 block text-sm font-medium text-gray-700">
          Reason
          <input
            type="text"
            value={reason}
            maxLength={255}
            placeholder="e.g. phone can't share location; replacing it"
            onChange={e => setReason(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-gray-300 px-3 py-2 text-sm"
          />
        </label>
        <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
          {current ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => save(false)}
              className="text-sm font-medium text-red-700 hover:underline disabled:opacity-60"
            >
              End exemption
            </button>
          ) : (
            <span />
          )}
          <div className="flex gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg px-3 py-2 text-sm font-medium text-gray-600 hover:text-gray-900"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => save(true)}
              className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-60"
            >
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              {current ? 'Save' : 'Exempt'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

const distanceText = (m: number | null) =>
  m == null ? '—' : m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${m} m`;

/**
 * End-of-day review: people whose phone's GPS was too weak to clock them in,
 * but whose readings add up to an hour or more near the office. Approving
 * clocks them in at their first such reading (or moves a later clock-in
 * earlier); rejecting changes nothing.
 */
const WeakGpsReview: React.FC<{ date: string }> = ({ date }) => {
  const queryClient = useQueryClient();
  const { success, error: showError } = useToast();
  const [busy, setBusy] = useState<number | null>(null);
  const { data } = useQuery({
    queryKey: ['weak-gps', date],
    queryFn: () => clockService.getWeakGps({ date }),
    retry: false,
  });
  const items = data?.items || [];
  if (items.length === 0) return null;
  const pending = items.filter(i => i.status === 'pending').length;

  const review = async (it: WeakGpsClockIn, decision: 'approve' | 'reject') => {
    setBusy(it.id);
    try {
      await clockService.reviewWeakGps({ id: it.id, decision });
      success(
        decision === 'approve'
          ? it.kind === 'clock_out'
            ? `${it.name} is clocked out at ${it.proposed_time}.`
            : `${it.name} is clocked in from ${it.proposed_time}.`
          : `Rejected; ${it.name}'s attendance is unchanged.`
      );
      queryClient.invalidateQueries({ queryKey: ['weak-gps', date] });
      queryClient.invalidateQueries({ queryKey: ['staff-location-log'] });
    } catch (e) {
      showError((e as { message?: string })?.message || 'Could not save.');
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-4">
      <h2 className="text-sm font-semibold text-amber-900">
        Attendance to review{pending > 0 ? ` · ${pending} waiting` : ''}
      </h2>
      <ul className="mt-0.5 list-disc space-y-0.5 pl-4 text-xs text-amber-900/80">
        <li>
          <strong>Clock in</strong>: their phone&apos;s GPS was too weak to clock them in, but their
          readings put them near the office for {data?.min_minutes ?? 60}+ minutes with nothing
          clearly away in between. Approving clocks them in at their first such reading.
        </li>
        <li>
          <strong>Clock out</strong>: still clocked in when the day ended (weak GPS or forgot).
          Approving clocks them out at their last reading near the office; readings continue after
          office hours while someone is clocked in, so late stays count.
        </li>
      </ul>
      <ul className="mt-3 divide-y divide-amber-200">
        {items.map(it => (
          <li key={it.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2 text-sm">
            <div className="min-w-0 flex-1">
              <p className="font-medium text-gray-900">
                {it.name}{' '}
                <span className="font-normal text-gray-600">
                  {it.kind === 'clock_out' ? (
                    <>
                      — clock out at <strong>{it.proposed_time}</strong>
                      {it.current_clock_in && ` (clocked in at ${it.current_clock_in})`}
                    </>
                  ) : (
                    <>
                      — clock in at <strong>{it.proposed_time}</strong>
                      {it.status === 'pending' &&
                        it.current_clock_in &&
                        ` (clocked in at ${it.current_clock_in} so far)`}
                    </>
                  )}
                </span>
              </p>
              <p className="text-xs text-gray-600">
                {it.kind === 'clock_out' &&
                  `Last near the office at ${it.to}${
                    it.seen_away_at
                      ? `, then seen away at ${it.seen_away_at}`
                      : ', no readings after (Phoenix closed or phone off)'
                  } · `}
                {it.from}–{it.to} · {it.minutes} min · {it.readings_count} readings · typically{' '}
                {distanceText(it.median_distance_meters)} from the office (radius{' '}
                {distanceText(it.radius_meters)}), GPS ±{distanceText(it.median_accuracy_meters)}
                {it.branch_name ? ` · ${it.branch_name}` : ''}
              </p>
            </div>
            {it.status === 'pending' ? (
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={busy === it.id}
                  onClick={() => review(it, 'reject')}
                  className="rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-60"
                >
                  Reject
                </button>
                <button
                  type="button"
                  disabled={busy === it.id}
                  onClick={() => review(it, 'approve')}
                  className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-60"
                >
                  {busy === it.id && <Loader2 className="h-4 w-4 animate-spin" />}
                  Approve
                </button>
              </div>
            ) : (
              <span
                className={`rounded px-2 py-0.5 text-xs font-medium ${
                  it.status === 'approved'
                    ? 'bg-green-100 text-green-800'
                    : 'bg-gray-200 text-gray-700'
                }`}
              >
                {it.status === 'approved' ? 'Approved' : 'Rejected'}
                {it.reviewed_by ? ` by ${it.reviewed_by}` : ''}
              </span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
};

const SHOW_FIRST = 12;

const AppActivity: React.FC<{ events: StaffTrackingEventRow[] }> = ({ events }) => {
  const [all, setAll] = useState(false);
  const items = condenseActivity(events);
  const counts = new Map<string, number>();
  events.forEach(e => counts.set(e.label, (counts.get(e.label) || 0) + 1));
  const shown = all ? items : items.slice(0, SHOW_FIRST);
  return (
    <div className="mb-2 pl-5 text-xs text-gray-600">
      <p>
        <span className="font-medium text-gray-700">App activity:</span>{' '}
        {[...counts.entries()]
          .sort((a, b) => b[1] - a[1])
          .map(([label, n]) => `${label} ×${n}`)
          .join(' · ')}
      </p>
      <ul className="mt-1 space-y-0.5">
        {shown.map((it, i) => (
          <li key={i}>
            <span className="tabular-nums text-gray-500">
              {it.from}
              {it.to !== it.from && `–${it.to}`}
            </span>{' '}
            {it.label}
            {it.count > 1 && <span className="font-medium"> ×{it.count}</span>}
            {it.detail && <span className="text-gray-500"> ({it.detail})</span>}
          </li>
        ))}
      </ul>
      {items.length > SHOW_FIRST && (
        <button
          type="button"
          onClick={ev => {
            ev.stopPropagation();
            setAll(a => !a);
          }}
          className="mt-1 font-medium text-blue-600 hover:underline"
        >
          {all ? 'Show less' : `Show all ${items.length}`}
        </button>
      )}
    </div>
  );
};

const distance = (m: number | null) =>
  m == null ? '—' : m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${m} m`;

/**
 * Audit view: where staff were during office hours, from the readings the
 * app takes while Phoenix is open. Read-only; it doesn't affect attendance.
 */
const StaffLocationsPage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [date, setDate] = useState(() => {
    const raw = searchParams.get('date');
    return raw && /^\d{4}-\d{2}-\d{2}$/.test(raw) ? raw : localDateString();
  });
  const [open, setOpen] = useState<number | null>(null);
  const queryClient = useQueryClient();
  const { user, isDirectorPlus } = useAuth();
  const canExempt = Boolean(isDirectorPlus || user?.is_system_admin || user?.is_owner);
  const [exempting, setExempting] = useState<StaffLocationRow | null>(null);

  const { data, isLoading, error } = useQuery({
    queryKey: ['staff-location-log', date],
    queryFn: () => clockService.getLocationLog({ date }),
    retry: false,
  });

  const rows: StaffLocationRow[] = data?.staff || [];
  const archived = Boolean(data?.archived);
  const canExpand = (r: StaffLocationRow) =>
    !archived && Boolean(r.readings_count || (r.events || []).length);
  const hm = (mins: number) =>
    mins >= 60 ? `${Math.floor(mins / 60)}h ${mins % 60}m` : `${mins}m`;
  const errText = (error as { message?: string } | null)?.message;

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="mx-auto max-w-5xl px-4 py-4 sm:px-6 sm:py-8 lg:px-8">
        <div className="mb-6 flex items-center gap-4">
          <button
            onClick={() => navigate(-1)}
            className="rounded-lg p-2 hover:bg-gray-100"
            aria-label="Back"
          >
            <ArrowLeft className="h-5 w-5" />
          </button>
          <div className="min-w-0 flex-1">
            <h1 className="text-xl font-bold text-gray-900 sm:text-2xl">Staff Locations</h1>
            <p className="text-sm text-gray-600">
              Audit log of where staff were during office hours
              {data?.office_hours ? ` (${data.office_hours.start}–${data.office_hours.end})` : ''},
              taken every few minutes while Phoenix is open
              {data?.branch ? ` · ${data.branch.name}` : ' · all branches'}. It doesn&apos;t affect
              attendance.
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <input
              type="date"
              value={date}
              max={localDateString()}
              onChange={e => setDate(e.target.value || localDateString())}
              className="rounded-lg border border-gray-300 px-3 py-2 text-sm"
              aria-label="Date"
            />
            <Link
              to={`/hr/attendance/locations/map?date=${date}`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
            >
              <MapPin className="h-4 w-4" /> Map view
            </Link>
          </div>
        </div>

        <WeakGpsReview date={date} />

        {archived && (
          <p className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
            Detailed readings are kept for {data?.retention_days ?? 183} days (about 6 months). This
            day is older, so each person&apos;s daily summary is shown instead.
          </p>
        )}

        {isLoading ? (
          <div className="flex justify-center py-12">
            <Loader2 className="h-6 w-6 animate-spin text-gray-400" />
          </div>
        ) : errText ? (
          <p className="rounded-lg border bg-white p-6 text-center text-sm text-red-700">
            {errText}
          </p>
        ) : rows.length === 0 ? (
          <p className="rounded-lg border bg-white p-6 text-center text-sm text-gray-500">
            No staff found.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-lg border bg-white">
            <table className="w-full text-sm">
              <thead className="bg-gray-50 text-xs text-gray-500">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Staff</th>
                  <th className="px-3 py-2 text-left font-medium">Clocked</th>
                  <th className="px-3 py-2 text-left font-medium">Seen</th>
                  <th className="px-3 py-2 text-left font-medium">Readings</th>
                  <th className="px-3 py-2 text-left font-medium">Last reading</th>
                  <th className="px-3 py-2 text-left font-medium">Gaps</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(r => {
                  const expanded = open === r.staff_id;
                  return (
                    <React.Fragment key={r.staff_id}>
                      <tr
                        className={`border-t ${canExpand(r) ? 'cursor-pointer hover:bg-gray-50' : r.readings_count ? '' : 'text-gray-400'}`}
                        onClick={() => canExpand(r) && setOpen(expanded ? null : r.staff_id)}
                      >
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-1">
                            {canExpand(r) ? (
                              expanded ? (
                                <ChevronDown className="h-4 w-4 text-gray-400" />
                              ) : (
                                <ChevronRight className="h-4 w-4 text-gray-400" />
                              )
                            ) : (
                              <span className="w-4" />
                            )}
                            <span className="font-medium text-gray-900">{r.name}</span>
                            {r.location_exempt && (
                              <span
                                className="ml-1 rounded bg-purple-100 px-1.5 py-0.5 text-xs font-medium text-purple-800"
                                title={[
                                  r.location_exempt.reason,
                                  r.location_exempt.by && `by ${r.location_exempt.by}`,
                                ]
                                  .filter(Boolean)
                                  .join(' · ')}
                              >
                                Exempt
                                {r.location_exempt.until ? ` to ${r.location_exempt.until}` : ''}
                              </span>
                            )}
                            {canExempt && (
                              <button
                                type="button"
                                onClick={ev => {
                                  ev.stopPropagation();
                                  setExempting(r);
                                }}
                                className="ml-1 text-xs font-medium text-blue-600 hover:underline"
                              >
                                {r.location_exempt ? 'Change' : 'Exempt'}
                              </button>
                            )}
                          </div>
                          <div className="pl-5 text-xs text-gray-500">{r.branch_name}</div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-2">
                          {r.clock_in ? `${r.clock_in}–${r.clock_out ?? '…'}` : '—'}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2">
                          {r.first_seen ? `${r.first_seen}–${r.last_seen}` : 'Not seen'}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2">
                          {r.readings_count ? (
                            <>
                              {r.readings_count}{' '}
                              <span className="text-xs text-gray-500">
                                ({r.in_office_count} in · {r.away_count} away)
                              </span>
                              {r.summary && (
                                <span className="block text-xs text-gray-500">
                                  {hm(r.summary.in_office_minutes)} in office ·{' '}
                                  {hm(r.summary.away_minutes)} away
                                  {r.summary.offline_count > 0 &&
                                    ` · ${r.summary.offline_count} offline`}
                                </span>
                              )}
                            </>
                          ) : (
                            '0'
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2">
                          {r.readings_count && !archived ? (
                            <span className="inline-flex items-center gap-2">
                              <InOffice value={r.last_in_office} />
                              <span className="text-xs text-gray-500">
                                {distance(r.last_distance_meters)}
                              </span>
                            </span>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className="px-3 py-2 text-xs">
                          {r.summary && (r.gaps || []).length === 0 ? (
                            r.summary.gaps_count === 0 ? (
                              <span className="text-gray-400">—</span>
                            ) : (
                              <span>
                                {r.summary.gaps_count} · {r.summary.gap_minutes} min
                                {r.summary.intentional_gaps_count > 0 && (
                                  <span className="ml-1 rounded bg-red-100 px-1.5 py-0.5 font-medium text-red-800">
                                    {r.summary.intentional_gaps_count} by them
                                  </span>
                                )}
                              </span>
                            )
                          ) : (r.gaps || []).length === 0 ? (
                            <span className="text-gray-400">—</span>
                          ) : (
                            <span>
                              {r.gaps!.length} · {r.gaps!.reduce((n, g) => n + g.minutes, 0)} min
                              {r.gaps!.some(g => g.intentional) && (
                                <span className="ml-1 rounded bg-red-100 px-1.5 py-0.5 font-medium text-red-800">
                                  {r.gaps!.filter(g => g.intentional).length} by them
                                </span>
                              )}
                            </span>
                          )}
                        </td>
                      </tr>
                      {expanded && (
                        <tr className="bg-gray-50">
                          <td colSpan={6} className="px-3 pb-3 pt-1">
                            {(r.gaps || []).length > 0 && (
                              <div className="mb-2 pl-5 text-xs">
                                <p className="font-medium text-gray-700">Gaps in the log</p>
                                <ul className="mt-1 space-y-0.5">
                                  {r.gaps!.map((g, i) => (
                                    <li key={i}>
                                      <GapNote gap={g} />
                                    </li>
                                  ))}
                                </ul>
                              </div>
                            )}
                            {(r.events || []).length > 0 && <AppActivity events={r.events!} />}
                            <table className="w-full text-xs">
                              <thead className="text-gray-500">
                                <tr>
                                  <th className="py-1 pl-5 text-left font-medium">Time</th>
                                  <th className="py-1 text-left font-medium">Where</th>
                                  <th className="py-1 text-left font-medium">From office</th>
                                  <th className="py-1 text-left font-medium">Accuracy</th>
                                  <th className="py-1" />
                                </tr>
                              </thead>
                              <tbody>
                                {r.readings.map((x, i) => (
                                  <tr key={i} className="border-t border-gray-200">
                                    <td className="py-1 pl-5">
                                      {x.time}
                                      {x.sent_late && (
                                        <span
                                          className="ml-1 text-gray-400"
                                          title="Taken offline, sent later"
                                        >
                                          (offline)
                                        </span>
                                      )}
                                    </td>
                                    <td className="py-1">
                                      <InOffice value={x.in_office} />
                                    </td>
                                    <td className="py-1">{distance(x.distance_meters)}</td>
                                    <td className="py-1">
                                      {x.accuracy_meters != null ? `±${x.accuracy_meters} m` : '—'}
                                    </td>
                                    <td className="py-1 text-right">
                                      <a
                                        href={`https://www.google.com/maps?q=${x.latitude},${x.longitude}`}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="inline-flex items-center gap-1 text-blue-600 hover:underline"
                                      >
                                        Map <ExternalLink className="h-3 w-3" />
                                      </a>
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {exempting && (
        <ExemptionDialog
          row={exempting}
          onClose={() => setExempting(null)}
          onSaved={() => {
            setExempting(null);
            queryClient.invalidateQueries({ queryKey: ['staff-location-log'] });
          }}
        />
      )}
    </div>
  );
};

export default StaffLocationsPage;
