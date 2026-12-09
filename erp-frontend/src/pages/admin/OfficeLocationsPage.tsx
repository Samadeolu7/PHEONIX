import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  Crosshair,
  ExternalLink,
  Loader2,
  MapPin,
  Save,
  Send,
  Trash2,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { useBranches, branchKeys } from '../../hooks/useBranches';
import { branchService, Branch } from '../../services/branchService';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../../hooks/useToast';
import { getDevicePosition } from '../../utils/geolocation';
import BranchLocationReadings from '../../components/admin/BranchLocationReadings';

interface Draft {
  latitude: string;
  longitude: string;
  radius: string;
  /** Accuracy of the "use my current location" fix, if that's how it was set. */
  capturedAccuracy?: number;
}

const toDraft = (b: Branch): Draft => ({
  latitude: b.latitude != null && b.latitude !== '' ? String(b.latitude) : '',
  longitude: b.longitude != null && b.longitude !== '' ? String(b.longitude) : '',
  radius: String(b.attendance_radius_meters ?? 50),
});

const sameAsSaved = (d: Draft, b: Branch) => {
  const saved = toDraft(b);
  const num = (v: string) => (v === '' ? null : Number(v));
  return (
    num(d.latitude) === num(saved.latitude) &&
    num(d.longitude) === num(saved.longitude) &&
    Number(d.radius) === Number(saved.radius)
  );
};

/**
 * Where each branch's office is, for clock-in / clock-out. Staff can only
 * clock in within the radius of their branch's point (plus some extra room
 * for their phone's GPS accuracy). Admins and directors only — the backend
 * enforces the same rule.
 */
const OfficeLocationsPage: React.FC = () => {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user, isDirectorPlus } = useAuth();
  const { success, error: showError } = useToast();
  const canEdit = Boolean(isDirectorPlus || user?.is_system_admin || user?.is_owner);

  const { data, isLoading } = useBranches();
  const branches: Branch[] = useMemo(() => data?.results || [], [data]);

  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [locating, setLocating] = useState<number | null>(null);
  const [saving, setSaving] = useState<number | null>(null);
  const [requesting, setRequesting] = useState<number | null>(null);

  // Last saved values each draft was based on, so a point that changes on
  // the server (a staff reading, "Use this") refreshes untouched drafts.
  const bases = useRef<Record<number, Draft>>({});
  useEffect(() => {
    setDrafts(prev => {
      const next = { ...prev };
      branches.forEach(b => {
        const base = bases.current[b.id];
        const untouched =
          !next[b.id] ||
          (base &&
            next[b.id].latitude === base.latitude &&
            next[b.id].longitude === base.longitude &&
            next[b.id].radius === base.radius);
        const fresh = toDraft(b);
        if (untouched) next[b.id] = fresh;
        bases.current[b.id] = fresh;
      });
      return next;
    });
  }, [branches]);

  const update = (id: number, patch: Partial<Draft>) =>
    setDrafts(prev => ({ ...prev, [id]: { ...prev[id], ...patch } }));

  const captureHere = async (id: number) => {
    setLocating(id);
    try {
      // Wait longer here than for a clock-in: this point is the reference
      // everyone is measured against, so it's worth getting a precise fix.
      const pos = await getDevicePosition({ maxWaitMs: 15000, goodEnoughM: 15 });
      update(id, {
        latitude: pos.latitude.toFixed(6),
        longitude: pos.longitude.toFixed(6),
        capturedAccuracy: Math.round(pos.accuracy),
      });
      if (pos.accuracy > 50) {
        showError(
          `Location captured, but only accurate to about ±${Math.round(pos.accuracy)} m. ` +
            'For best results do this on a phone with GPS on, standing inside the office.'
        );
      } else {
        success(`Location captured (±${Math.round(pos.accuracy)} m) — remember to save.`);
      }
    } catch (e) {
      showError(e instanceof Error ? e.message : 'Could not get your location');
    } finally {
      setLocating(null);
    }
  };

  const save = async (b: Branch, clear = false) => {
    const d = drafts[b.id];
    if (!d) return;
    const lat = clear || d.latitude.trim() === '' ? null : Number(d.latitude);
    const lng = clear || d.longitude.trim() === '' ? null : Number(d.longitude);
    const radius = Number(d.radius);

    if ((lat === null) !== (lng === null)) {
      showError('Enter both latitude and longitude, or leave both blank.');
      return;
    }
    if (lat !== null && (Number.isNaN(lat) || lat < -90 || lat > 90)) {
      showError('Latitude must be between -90 and 90.');
      return;
    }
    if (lng !== null && (Number.isNaN(lng) || lng < -180 || lng > 180)) {
      showError('Longitude must be between -180 and 180.');
      return;
    }
    if (!Number.isFinite(radius) || radius < 10 || radius > 50000) {
      showError('Radius must be between 10 and 50,000 meters.');
      return;
    }

    setSaving(b.id);
    try {
      const saved = await branchService.patchBranch(b.id, {
        latitude: lat,
        longitude: lng,
        attendance_radius_meters: Math.round(radius),
        location_accuracy_meters: clear ? null : (d.capturedAccuracy ?? null),
      });
      setDrafts(prev => ({ ...prev, [b.id]: toDraft({ ...b, ...saved }) }));
      queryClient.invalidateQueries({ queryKey: branchKeys.all });
      queryClient.invalidateQueries({ queryKey: ['my-clock-status'] });
      success(
        clear ? `Office location cleared for ${b.name}` : `Office location saved for ${b.name}`
      );
    } catch (e) {
      const err = e as { details?: { detail?: string }; message?: string };
      showError(err?.details?.detail || err?.message || 'Failed to save office location');
    } finally {
      setSaving(null);
    }
  };

  const askBranch = async (b: Branch, close = false) => {
    if (
      !close &&
      !window.confirm(
        `Ask ${b.name} to capture its office location?\n\nEvery staff member working at ${b.name} ` +
          'will be unable to use Phoenix until they send a reading from inside the office, or until you close the request.'
      )
    ) {
      return;
    }
    setRequesting(b.id);
    try {
      await branchService.requestLocationCapture(b.id, close);
      queryClient.invalidateQueries({ queryKey: branchKeys.all });
      success(
        close
          ? `Request closed for ${b.name} — staff there can use Phoenix normally again.`
          : `Request sent. Staff at ${b.name} will be asked to capture the location the next time they open Phoenix.`
      );
    } catch (e) {
      const err = e as { details?: { detail?: string }; message?: string };
      showError(err?.details?.detail || err?.message || 'Failed to update the request');
    } finally {
      setRequesting(null);
    }
  };

  const formatWhen = (iso?: string | null) =>
    iso
      ? new Date(iso).toLocaleString([], {
          day: 'numeric',
          month: 'short',
          hour: '2-digit',
          minute: '2-digit',
        })
      : '';

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-4 sm:py-8">
        <div className="flex items-center gap-4 mb-4">
          <button
            onClick={() => navigate(-1)}
            className="p-2 hover:bg-gray-100 rounded-lg"
            aria-label="Back"
          >
            <ArrowLeft className="h-5 w-5" />
          </button>
          <div>
            <h1 className="text-xl sm:text-2xl font-bold text-gray-900">Office Locations</h1>
            <p className="text-sm text-gray-600">
              Where staff of each branch must be to clock in and out.
            </p>
          </div>
        </div>

        <div className="mb-6 rounded-lg border border-blue-100 bg-blue-50 p-4 text-sm text-blue-900 space-y-1">
          <p>
            The saved radius is the office boundary shown on Staff Location Map. For one building,
            start with <strong>30–50 m</strong>. Readings outside that boundary but within the
            phone&apos;s reported GPS uncertainty are marked unclear, not in-office. Clock-in/out
            separately allows extra room for GPS accuracy (up to 300 m) so a poor indoor fix
            doesn&apos;t automatically block staff.
          </p>
          <p>
            Not at the branch? Tap <strong>Ask branch staff to capture</strong>. Every staff member
            working there then sees a full-screen prompt and can&apos;t use Phoenix until they send
            a reading from inside the office (±100 m or better). The most precise reading becomes
            the office point automatically; you can pick a different one below. The request stays
            open until you tap <strong>Close request</strong>. Or, if you&apos;re there yourself,
            tap <strong>Use my current location</strong> and <strong>Save</strong>. A branch with no
            location set doesn&apos;t check location at all.
          </p>
        </div>

        {!canEdit && (
          <div className="mb-6 rounded-lg border border-yellow-200 bg-yellow-50 p-4 text-sm text-yellow-800">
            Only administrators and directors can change office locations. You can view them here.
          </div>
        )}

        {isLoading ? (
          <div className="flex justify-center py-16">
            <Loader2 className="h-6 w-6 animate-spin text-blue-600" />
          </div>
        ) : branches.length === 0 ? (
          <p className="py-16 text-center text-gray-500">No branches found.</p>
        ) : (
          <div className="space-y-4">
            {branches.map(b => {
              const d = drafts[b.id] || toDraft(b);
              const hasPoint = d.latitude !== '' && d.longitude !== '';
              const dirty = !sameAsSaved(d, b);
              const savedHasPoint =
                b.latitude != null &&
                b.latitude !== '' &&
                b.longitude != null &&
                b.longitude !== '';
              return (
                <div key={b.id} className="bg-white rounded-lg border shadow-sm p-4 sm:p-5">
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
                    <div className="flex items-center gap-2 min-w-0">
                      <MapPin
                        className={`h-5 w-5 flex-shrink-0 ${savedHasPoint ? 'text-green-600' : 'text-gray-400'}`}
                      />
                      <h2 className="font-semibold text-gray-900 truncate">{b.name}</h2>
                      <span className="text-xs text-gray-500">{b.code}</span>
                    </div>
                    <span
                      className={`text-xs font-medium px-2 py-0.5 rounded-full ${
                        savedHasPoint ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-600'
                      }`}
                    >
                      {savedHasPoint ? 'Location set' : 'Not set — location not checked'}
                    </span>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <label className="block">
                      <span className="block text-xs font-medium text-gray-600 mb-1">Latitude</span>
                      <input
                        type="number"
                        step="0.000001"
                        inputMode="decimal"
                        disabled={!canEdit}
                        value={d.latitude}
                        onChange={e =>
                          update(b.id, { latitude: e.target.value, capturedAccuracy: undefined })
                        }
                        placeholder="e.g. 6.524400"
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 disabled:bg-gray-50"
                      />
                    </label>
                    <label className="block">
                      <span className="block text-xs font-medium text-gray-600 mb-1">
                        Longitude
                      </span>
                      <input
                        type="number"
                        step="0.000001"
                        inputMode="decimal"
                        disabled={!canEdit}
                        value={d.longitude}
                        onChange={e =>
                          update(b.id, { longitude: e.target.value, capturedAccuracy: undefined })
                        }
                        placeholder="e.g. 3.379200"
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 disabled:bg-gray-50"
                      />
                    </label>
                    <label className="block">
                      <span className="block text-xs font-medium text-gray-600 mb-1">
                        Allowed radius (meters)
                      </span>
                      <input
                        type="number"
                        min={10}
                        max={50000}
                        step={10}
                        disabled={!canEdit}
                        value={d.radius}
                        onChange={e => update(b.id, { radius: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 disabled:bg-gray-50"
                      />
                    </label>
                  </div>

                  <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-gray-500">
                    {d.capturedAccuracy !== undefined && (
                      <span>Captured with ±{d.capturedAccuracy} m accuracy</span>
                    )}
                    {Number(d.radius) > 300 && (
                      <span className="font-medium text-amber-700">
                        This radius covers a wide area; use 30–50 m for one building.
                      </span>
                    )}
                    {hasPoint && (
                      <a
                        href={`https://www.google.com/maps?q=${d.latitude},${d.longitude}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-blue-600 hover:underline"
                      >
                        Check on map <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                    <span>One building: 30–50 m. Larger compounds may need more.</span>
                  </div>

                  {savedHasPoint && b.location_captured_at && (
                    <p className="mt-2 text-xs text-gray-600">
                      Set{b.location_captured_by_name ? ` by ${b.location_captured_by_name}` : ''}{' '}
                      on {formatWhen(b.location_captured_at)}
                      {b.location_accuracy_meters != null &&
                        ` · accurate to ±${b.location_accuracy_meters} m`}
                    </p>
                  )}

                  {b.location_capture_open && (
                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs sm:text-sm text-amber-900">
                      <span>
                        Capture request open since {formatWhen(b.location_capture_requested_at)} ·{' '}
                        {b.location_readings_count ?? 0} reading
                        {b.location_readings_count === 1 ? '' : 's'} received. Staff at {b.name} who
                        haven&apos;t sent one can&apos;t use Phoenix until you close it.
                      </span>
                      {canEdit && (
                        <button
                          type="button"
                          onClick={() => askBranch(b, true)}
                          disabled={requesting !== null}
                          className="inline-flex items-center gap-1 rounded-md bg-amber-600 px-3 py-1.5 font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                        >
                          {requesting === b.id && <Loader2 className="h-3 w-3 animate-spin" />}
                          Close request
                        </button>
                      )}
                    </div>
                  )}

                  {canEdit && (
                    <BranchLocationReadings
                      branch={b}
                      onPointChanged={updated => {
                        const fresh = toDraft({ ...b, ...updated });
                        bases.current[b.id] = fresh;
                        setDrafts(prev => ({ ...prev, [b.id]: fresh }));
                      }}
                    />
                  )}

                  {canEdit && (
                    <div className="mt-4 flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => captureHere(b.id)}
                        disabled={locating !== null}
                        className="inline-flex items-center gap-2 px-3 py-2 text-sm font-medium rounded-lg border border-blue-200 text-blue-700 hover:bg-blue-50 disabled:opacity-50"
                      >
                        {locating === b.id ? (
                          <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                          <Crosshair className="h-4 w-4" />
                        )}
                        {locating === b.id ? 'Locating…' : 'Use my current location'}
                      </button>
                      {!b.location_capture_open && (
                        <button
                          type="button"
                          onClick={() => askBranch(b)}
                          disabled={requesting !== null}
                          className="inline-flex items-center gap-2 px-3 py-2 text-sm font-medium rounded-lg border border-gray-300 text-gray-700 hover:bg-gray-50 disabled:opacity-50"
                        >
                          {requesting === b.id ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                          ) : (
                            <Send className="h-4 w-4" />
                          )}
                          Ask branch staff to capture
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => save(b)}
                        disabled={!dirty || saving !== null}
                        className="inline-flex items-center gap-2 px-3 py-2 text-sm font-medium rounded-lg bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50"
                      >
                        {saving === b.id ? (
                          <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                          <Save className="h-4 w-4" />
                        )}
                        Save
                      </button>
                      {savedHasPoint && (
                        <button
                          type="button"
                          onClick={() => {
                            if (
                              window.confirm(
                                `Clear the office location for ${b.name}? Staff there will be able to clock in from anywhere.`
                              )
                            ) {
                              save(b, true);
                            }
                          }}
                          disabled={saving !== null}
                          className="inline-flex items-center gap-2 px-3 py-2 text-sm font-medium rounded-lg text-red-600 hover:bg-red-50 disabled:opacity-50"
                        >
                          <Trash2 className="h-4 w-4" /> Clear
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};

export default OfficeLocationsPage;
