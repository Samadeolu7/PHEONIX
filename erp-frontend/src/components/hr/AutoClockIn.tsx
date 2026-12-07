import React, { useCallback, useEffect, useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../../contexts/ToastContext';
import { clockService } from '../../services/clockService';
import { getDevicePosition } from '../../utils/geolocation';

/** How often to look again while someone is logged in. */
const CHECK_EVERY_MS = 3 * 60 * 1000;

/**
 * Runs in the background while someone is logged in, every few minutes and
 * whenever the tab comes back into view, reading the device's location once
 * per check for two things:
 *
 * 1. Automatic clock-in: a staff member is clocked in as soon as they're
 *    logged in and at the office. The server decides whether they're within
 *    the branch's radius; attempts from elsewhere are refused and retried.
 *    Only for branches with an office location set. Clock-out stays manual.
 * 2. Office-hours location log (audit only): during office hours the reading
 *    is also sent to the server's log. It never affects clock-in/out or
 *    attendance, and nothing is shown to the user.
 *
 * Every failure (no GPS, permission denied, not at the office) is silent.
 */
const AutoClockIn: React.FC = () => {
  const { isAuthenticated, user } = useAuth();
  const { success } = useToast();
  const queryClient = useQueryClient();
  const busy = useRef(false);
  const noStaffProfile = useRef(false);

  const check = useCallback(async () => {
    if (busy.current || noStaffProfile.current) return;
    busy.current = true;
    try {
      let status;
      try {
        status = await clockService.getMyStatus();
      } catch (e) {
        if ((e as { status?: number })?.status === 404) noStaffProfile.current = true;
        return;
      }
      if (!status?.staff) return;

      const branch = status.branch;
      const wantClockIn =
        !status.is_clocked_in && !status.today?.clock_in && !!branch?.has_location;
      const wantLog = !!status.office_hours?.now_within;
      if (!wantClockIn && !wantLog) return;

      try {
        const perm = await navigator.permissions?.query({ name: 'geolocation' });
        if (perm?.state === 'denied') return;
      } catch {
        /* Permissions API unavailable: just try */
      }

      const pos = await getDevicePosition({ maxWaitMs: 15000, goodEnoughM: 30 });
      const fix = { latitude: pos.latitude, longitude: pos.longitude, accuracy: pos.accuracy };

      if (wantLog) {
        clockService.locationPing(fix).catch(() => {
          /* audit log only */
        });
      }

      if (wantClockIn && branch) {
        try {
          const record = await clockService.clockIn(fix);
          queryClient.invalidateQueries({ queryKey: ['my-clock-status'] });
          const time = (record?.clock_in || '').slice(0, 5);
          success(
            `You're at ${branch.name} — clocked in automatically${time ? ` at ${time}` : ''}.`
          );
        } catch {
          // Not at the office yet — try again later.
        }
      }
    } catch {
      // No GPS fix etc. — try again later.
    } finally {
      busy.current = false;
    }
  }, [queryClient, success]);

  useEffect(() => {
    if (!isAuthenticated || !user?.id) {
      noStaffProfile.current = false;
      return;
    }
    check();
    const timer = window.setInterval(check, CHECK_EVERY_MS);
    const onVisible = () => {
      if (document.visibilityState === 'visible') check();
    };
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [isAuthenticated, user?.id, check]);

  return null;
};

export default AutoClockIn;
