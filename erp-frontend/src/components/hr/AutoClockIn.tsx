import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { LogOut, MapPinOff, RefreshCw } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../../contexts/ToastContext';
import { clockService } from '../../services/clockService';
import { MyClockStatus } from '../../types/leaveBalance';
import { getDevicePosition, LocationError } from '../../utils/geolocation';
import {
  flushQueuedReadings,
  queueReading,
  sendTrackingEvent,
  withinOfficeHours,
} from '../../utils/locationTracking';

/** How often to look again while someone is logged in. */
const CHECK_EVERY_MS = 3 * 60 * 1000;

const isNetworkFailure = (e: unknown) => {
  const status = (e as { status?: number })?.status;
  return status === undefined || status === 0;
};

/**
 * Runs in the background while someone is logged in, every few minutes and
 * whenever the tab comes back into view, reading the device's location once
 * per check for:
 *
 * 1. Automatic clock-in once they're logged in and at the office (the server
 *    checks the branch radius). Clock-out stays manual; after office hours a
 *    reminder to clock out is shown once.
 * 2. The office-hours location log (audit only): the reading is sent to the
 *    server. Offline, it's kept on the device and uploaded with its own time
 *    once the connection is back. Closing Phoenix, sending it to the
 *    background, coming back, logging out and location problems are reported
 *    too, so gaps in the log can be explained.
 * 3. Location is mandatory during office hours (directors/admins excepted):
 *    if it's blocked, Phoenix is covered by a screen asking to turn it on.
 *
 * Failures are otherwise silent.
 */
const AutoClockIn: React.FC = () => {
  const { isAuthenticated, user, logout } = useAuth();
  const { success, info } = useToast();
  const queryClient = useQueryClient();
  const busy = useRef(false);
  const noStaffProfile = useRef(false);
  const lastStatus = useRef<MyClockStatus | null>(null);
  const lastProblem = useRef<string | null>(null);
  const [blocked, setBlocked] = useState(false);

  const tracking = () =>
    !!lastStatus.current?.staff && withinOfficeHours(lastStatus.current?.office_hours);

  const reportProblem = (kind: 'location_blocked' | 'location_unavailable' | null) => {
    if (kind && kind !== lastProblem.current && tracking()) sendTrackingEvent(kind);
    lastProblem.current = kind;
  };

  const check = useCallback(async () => {
    if (busy.current || noStaffProfile.current) return;
    busy.current = true;
    try {
      let status: MyClockStatus | null = null;
      try {
        status = await clockService.getMyStatus();
      } catch (e) {
        if ((e as { status?: number })?.status === 404) {
          noStaffProfile.current = true;
          return;
        }
        // Offline: keep logging on the device during office hours.
        if (isNetworkFailure(e) && tracking()) {
          try {
            const pos = await getDevicePosition({ maxWaitMs: 15000, goodEnoughM: 30 });
            queueReading({
              latitude: pos.latitude,
              longitude: pos.longitude,
              accuracy: pos.accuracy,
              taken_at: new Date().toISOString(),
            });
          } catch {
            /* no fix */
          }
        }
        return;
      }
      if (!status?.staff) return;
      lastStatus.current = status;
      flushQueuedReadings().catch(() => {});

      const branch = status.branch;
      const wantClockIn =
        !status.is_clocked_in && !status.today?.clock_in && !!branch?.has_location;
      const wantLog = !!status.office_hours?.now_within;

      // Office hours are over and they're still clocked in: remind once a day.
      if (status.is_clocked_in && !wantLog && status.office_hours) {
        const hhmm = new Date().toTimeString().slice(0, 5);
        const key = `clockOutReminder:${status.date}`;
        if (hhmm >= status.office_hours.end && !localStorage.getItem(key)) {
          localStorage.setItem(key, '1');
          info('Office hours are over. Remember to clock out before you leave.');
        }
      }

      if (!wantClockIn && !wantLog && !status.location_required) {
        setBlocked(false);
        return;
      }

      let denied = false;
      try {
        const perm = await navigator.permissions?.query({ name: 'geolocation' });
        denied = perm?.state === 'denied';
      } catch {
        /* Permissions API unavailable: find out by asking */
      }
      if (denied) {
        setBlocked(!!status.location_required);
        reportProblem('location_blocked');
        return;
      }

      let pos;
      try {
        pos = await getDevicePosition({ maxWaitMs: 15000, goodEnoughM: 30 });
      } catch (e) {
        const kind = e instanceof LocationError ? e.kind : 'unavailable';
        if (kind === 'denied') {
          setBlocked(!!status.location_required);
          reportProblem('location_blocked');
        } else {
          reportProblem('location_unavailable');
        }
        return;
      }
      setBlocked(false);
      reportProblem(null);
      const fix = { latitude: pos.latitude, longitude: pos.longitude, accuracy: pos.accuracy };

      if (wantLog) {
        clockService.locationPing(fix).catch(err => {
          if (isNetworkFailure(err)) queueReading({ ...fix, taken_at: new Date().toISOString() });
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
      // Try again later.
    } finally {
      busy.current = false;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient, success, info]);

  useEffect(() => {
    if (!isAuthenticated || !user?.id) {
      noStaffProfile.current = false;
      lastStatus.current = null;
      lastProblem.current = null;
      setBlocked(false);
      return;
    }
    check();
    const timer = window.setInterval(check, CHECK_EVERY_MS);
    const onVisibility = () => {
      if (document.visibilityState === 'visible') {
        if (tracking()) sendTrackingEvent('returned');
        check();
      } else if (tracking()) {
        sendTrackingEvent('backgrounded');
      }
    };
    const onPageHide = (e: PageTransitionEvent) => {
      // persisted = kept in the back/forward cache, not really closed.
      if (!e.persisted && tracking()) sendTrackingEvent('closed');
    };
    const onOnline = () => {
      flushQueuedReadings().catch(() => {});
      check();
    };
    window.addEventListener('focus', check);
    window.addEventListener('online', onOnline);
    window.addEventListener('pagehide', onPageHide);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', check);
      window.removeEventListener('online', onOnline);
      window.removeEventListener('pagehide', onPageHide);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [isAuthenticated, user?.id, check]);

  if (!blocked || !isAuthenticated) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="location-required-title"
      className="fixed inset-0 z-[10001] flex items-center justify-center overflow-y-auto bg-gray-900/80 p-4"
    >
      <div className="w-full max-w-lg rounded-xl bg-white shadow-2xl">
        <div className="border-b px-5 py-4">
          <h2
            id="location-required-title"
            className="flex items-center gap-2 text-lg font-semibold text-gray-900"
          >
            <MapPinOff className="h-5 w-5 text-red-600" /> Turn on location to continue
          </h2>
          <p className="mt-1 text-sm text-gray-600">
            Location must stay on while you use Phoenix during office hours
            {lastStatus.current?.office_hours
              ? ` (${lastStatus.current.office_hours.start}–${lastStatus.current.office_hours.end})`
              : ''}
            . It&apos;s blocked for this site on this device.
          </p>
        </div>
        <div className="space-y-2 px-5 py-4 text-sm text-gray-700">
          <p>
            <strong>Chrome on Android / computer:</strong> tap the icon left of the address bar →{' '}
            <em>Permissions</em> (or <em>Site settings</em>) → <em>Location</em> → <em>Allow</em>.
          </p>
          <p>
            <strong>iPhone:</strong> Settings → Privacy &amp; Security → Location Services → your
            browser (or Phoenix) → <em>While Using the App</em>, then reload.
          </p>
          <p>Also check location / GPS is switched on for the phone itself.</p>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t px-5 py-3">
          <button
            type="button"
            onClick={() => check()}
            className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
          >
            <RefreshCw className="h-4 w-4" /> I&apos;ve turned it on — try again
          </button>
          <button
            type="button"
            onClick={() => logout()}
            className="inline-flex items-center gap-1 text-sm font-medium text-gray-700 hover:text-gray-900"
          >
            <LogOut className="h-4 w-4" /> Log out
          </button>
        </div>
      </div>
    </div>
  );
};

export default AutoClockIn;
