import React, { useCallback, useEffect, useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../../contexts/ToastContext';
import { clockService } from '../../services/clockService';
import { getDevicePosition } from '../../utils/geolocation';

/** How often to look again while someone is logged in but not yet clocked in. */
const CHECK_EVERY_MS = 3 * 60 * 1000;

/**
 * Automatic clock-in: a staff member is clocked in as soon as both are
 * true — they're logged into Phoenix and they're at the office.
 *
 * While logged in and not yet clocked in today, this reads the device's
 * location on load, every few minutes, and whenever the tab comes back into
 * view, and asks the server to clock them in. The server decides whether
 * they're within the branch's radius (plus the GPS-accuracy allowance), so
 * attempts from elsewhere are simply refused and tried again later.
 *
 * Skipped when: no staff profile, already clocked in (or out) today, the
 * branch has no office location set (there's no way to tell "at the
 * office"), or the user still owes a location-capture reading. Clocking
 * out stays manual.
 */
const AutoClockIn: React.FC = () => {
  const { isAuthenticated, user } = useAuth();
  const { success } = useToast();
  const queryClient = useQueryClient();
  const busy = useRef(false);
  // Stop for the rest of the day once clocked in, or for the session when
  // there's no staff profile — no point asking for location again.
  const doneFor = useRef<string | null>(null);

  const attempt = useCallback(async () => {
    if (busy.current || doneFor.current === 'session') return;
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    busy.current = true;
    try {
      let status;
      try {
        status = await clockService.getMyStatus();
      } catch (e) {
        const code = (e as { status?: number })?.status;
        if (code === 404) doneFor.current = 'session'; // no staff profile
        return;
      }
      if (!status?.staff) return;
      if (status.is_clocked_in || status.today?.clock_in) {
        doneFor.current = status.date;
        return;
      }
      if (doneFor.current === status.date) return;
      const branch = status.branch;
      if (!branch?.has_location || branch.location_capture_needed) return;

      try {
        const perm = await navigator.permissions?.query({ name: 'geolocation' });
        if (perm?.state === 'denied') return;
      } catch {
        /* Permissions API unavailable: just try */
      }

      const pos = await getDevicePosition({ maxWaitMs: 15000, goodEnoughM: 30 });
      const record = await clockService.clockIn({
        latitude: pos.latitude,
        longitude: pos.longitude,
        accuracy: pos.accuracy,
      });
      doneFor.current = status.date;
      queryClient.invalidateQueries({ queryKey: ['my-clock-status'] });
      const time = (record?.clock_in || '').slice(0, 5);
      success(`You're at ${branch.name} — clocked in automatically${time ? ` at ${time}` : ''}.`);
    } catch {
      // Not at the office yet, no GPS fix, etc. — try again later.
    } finally {
      busy.current = false;
    }
  }, [queryClient, success]);

  useEffect(() => {
    if (!isAuthenticated || !user?.id) {
      doneFor.current = null;
      return;
    }
    attempt();
    const timer = window.setInterval(attempt, CHECK_EVERY_MS);
    const onVisible = () => {
      if (document.visibilityState === 'visible') attempt();
    };
    window.addEventListener('focus', attempt);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', attempt);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [isAuthenticated, user?.id, attempt]);

  return null;
};

export default AutoClockIn;
