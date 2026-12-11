import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Loader2, LogOut, MapPin, MapPinOff, RefreshCw } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../../contexts/ToastContext';
import { clockService } from '../../services/clockService';
import { MyClockStatus } from '../../types/leaveBalance';
import { getDevicePosition, LocationError } from '../../utils/geolocation';
import { describeDevice, isAndroid, isAndroidDesktopMode, isIos } from '../../utils/installApp';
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
  // 'site': location is blocked for Phoenix in the browser. 'device': the
  // site isn't blocked, but the phone/browser app itself refused (no OS
  // permission for the browser, or Location Services off).
  const [blockedBy, setBlockedBy] = useState<'site' | 'device'>('site');

  const tracking = () =>
    !!lastStatus.current?.staff && withinOfficeHours(lastStatus.current?.office_hours);

  const [asking, setAsking] = useState(false);
  // What happened the last time they tapped "Allow location".
  const [outcome, setOutcome] = useState<Diagnosis | null>(null);

  const reportProblem = (
    kind: 'location_blocked' | 'location_unavailable' | null,
    why?: string
  ) => {
    if (kind && kind !== lastProblem.current && tracking()) {
      sendTrackingEvent(kind, [why, describeDevice()].filter(Boolean).join(' · '));
    }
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
      const inOfficeHours = !!status.office_hours?.now_within;
      // Logged during office hours, and after them while still clocked in
      // (so a late stay shows, and a forgotten clock-out can be proposed
      // at the right time). Stops the moment they clock out.
      const wantLog = inOfficeHours || !!status.is_clocked_in;

      // Office hours are over and they're still clocked in: remind once a day.
      if (status.is_clocked_in && !inOfficeHours && status.office_hours) {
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
        setBlockedBy('site');
        setBlocked(!!status.location_required);
        reportProblem('location_blocked', DIAGNOSES.site.reason);
        return;
      }

      let pos;
      try {
        pos = await getDevicePosition({ maxWaitMs: 15000, goodEnoughM: 30 });
      } catch (e) {
        const kind = e instanceof LocationError ? e.kind : 'unavailable';
        if (kind === 'denied') {
          setBlockedBy('device');
          setBlocked(!!status.location_required);
          reportProblem('location_blocked', DIAGNOSES.device.reason);
        } else {
          reportProblem(
            'location_unavailable',
            kind === 'timeout' ? DIAGNOSES.timeout.reason : DIAGNOSES.off.reason
          );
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

  /**
   * "Allow location": asks for the location straight from the tap, which is
   * when phones show their own Allow popup (or Android's "let Chrome use
   * location" dialog). If it still fails, says exactly what the phone
   * reported, and records the attempt for the audit log.
   */
  const allowNow = async () => {
    setAsking(true);
    setOutcome(null);
    let state: string | undefined;
    try {
      state = (await navigator.permissions?.query({ name: 'geolocation' }))?.state;
    } catch {
      /* not supported */
    }
    try {
      await getDevicePosition({ maxWaitMs: 20000, goodEnoughM: 50 });
      sendTrackingEvent('location_retry', `Location working · ${describeDevice()}`);
      lastProblem.current = null;
      setBlocked(false);
      success('Location is on. Thank you.');
      check();
    } catch (e) {
      const kind = e instanceof LocationError ? e.kind : 'unavailable';
      const d =
        kind === 'denied'
          ? state === 'denied'
            ? DIAGNOSES.site
            : DIAGNOSES.device
          : kind === 'timeout'
            ? DIAGNOSES.timeout
            : DIAGNOSES.off;
      setOutcome(d);
      if (kind === 'denied') setBlockedBy(state === 'denied' ? 'site' : 'device');
      sendTrackingEvent('location_retry', `${d.reason} · ${describeDevice()}`);
    } finally {
      setAsking(false);
    }
  };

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
            .{' '}
            {blockedBy === 'site'
              ? 'It’s blocked for Phoenix in this browser.'
              : 'This phone or browser isn’t letting Phoenix read your location.'}
          </p>
        </div>
        <div className="space-y-3 px-5 py-4 text-sm text-gray-700">
          <button
            type="button"
            onClick={allowNow}
            disabled={asking}
            className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-blue-600 px-4 py-3 text-base font-semibold text-white hover:bg-blue-700 disabled:opacity-60"
          >
            {asking ? <Loader2 className="h-5 w-5 animate-spin" /> : <MapPin className="h-5 w-5" />}
            Allow location
          </button>
          <p className="text-center text-xs text-gray-500">
            Tap it, then tap <strong>Allow</strong> on the popup your phone shows.
          </p>
          {outcome && (
            <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-900">
              <p className="font-semibold">Your phone said: {outcome.reason}.</p>
              <p className="mt-1">{outcome.fix}</p>
            </div>
          )}
          <details open={!!outcome}>
            <summary className="cursor-pointer font-medium text-gray-900">
              No popup? Step-by-step help
            </summary>
            <div className="mt-2 space-y-3">
              <LocationSteps blockedBy={blockedBy} />
            </div>
          </details>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t px-5 py-3">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex items-center gap-2 rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
          >
            <RefreshCw className="h-4 w-4" /> Reload Phoenix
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

interface Diagnosis {
  reason: string;
  fix: string;
}

/** What a failed location request means, and the one thing to do about it. */
const DIAGNOSES: Record<'site' | 'device' | 'off' | 'timeout', Diagnosis> = {
  site: {
    reason: 'location is blocked for this site in the browser',
    fix: isIos()
      ? 'Tap aA in the address bar → Website Settings → Location → Allow, then tap Allow location again.'
      : 'Tap the icon to the left of the web address → Permissions → Reset permissions (or Location → Allow), then tap Allow location again and choose Allow.',
  },
  device: {
    reason: isIos()
      ? 'Location Services is off for this browser in the iPhone settings'
      : 'the browser app itself is not allowed to use location in the phone settings',
    fix: isIos()
      ? 'Settings → Privacy & Security → Location Services: turn it on, then Safari Websites (or Chrome) → While Using the App. Come back and tap Allow location.'
      : 'Phone Settings → Apps → Chrome (or the browser you use) → Permissions → Location → Allow only while using the app. Come back and tap Allow location.',
  },
  off: {
    reason: "the phone's location (GPS) is switched off or has no signal",
    fix: 'Swipe down from the top of the screen and turn on Location, then tap Allow location again.',
  },
  timeout: {
    reason: 'no location fix yet',
    fix: 'Make sure Location is on, move nearer a window or outside for a moment, then tap Allow location again.',
  },
};

const Step: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div>
    <p className="font-semibold text-gray-900">{title}</p>
    <ol className="mt-1 list-decimal space-y-0.5 pl-5">{children}</ol>
  </div>
);

/** The steps for this device only (Android, iPhone or computer). */
const LocationSteps: React.FC<{ blockedBy: 'site' | 'device' }> = ({ blockedBy }) => {
  if (isIos()) {
    const chrome = /crios/i.test(navigator.userAgent);
    return (
      <>
        <Step title="1. Phone settings">
          <li>
            Open <strong>Settings → Privacy &amp; Security → Location Services</strong> and make
            sure it&apos;s <strong>on</strong>.
          </li>
          <li>
            In the same list tap <strong>{chrome ? 'Chrome' : 'Safari Websites'}</strong> →{' '}
            <em>While Using the App</em> (and turn on <em>Precise Location</em>).
          </li>
        </Step>
        <Step title="2. Website setting">
          {chrome ? (
            <li>
              Reopen Phoenix and tap <strong>Allow</strong> when asked for your location.
            </li>
          ) : (
            <>
              <li>
                <strong>Settings → Apps → Safari → Location</strong> → <em>Ask</em> or{' '}
                <em>Allow</em>.
              </li>
              <li>
                In Safari, tap <strong>aA</strong> (or ⋯) in the address bar →{' '}
                <strong>Website Settings → Location → Allow</strong>.
              </li>
            </>
          )}
        </Step>
        <p className="text-xs text-gray-500">
          If you asked for the desktop website, tap <strong>aA</strong> →{' '}
          <em>Request Mobile Website</em>. Then come back and tap <strong>Allow location</strong>.
        </p>
      </>
    );
  }
  if (isAndroid()) {
    return (
      <>
        {isAndroidDesktopMode() && (
          <p className="rounded-lg bg-amber-50 p-2 text-amber-900">
            <strong>Desktop site is on.</strong> Tap ⋮ at the top right and untick{' '}
            <strong>Desktop site</strong> first.
          </p>
        )}
        <Step title={blockedBy === 'site' ? '1. Allow Phoenix (most likely)' : '1. Allow Phoenix'}>
          <li>
            Tap the icon to the left of the web address → <strong>Permissions</strong> (or{' '}
            <strong>Site settings</strong>) → <strong>Location → Allow</strong>.
          </li>
          <li>
            Or: ⋮ → <strong>Settings → Site settings → Location</strong>, tap{' '}
            <strong>{window.location.hostname}</strong> under <em>Blocked</em> and set it to{' '}
            <em>Allow</em>.
          </li>
        </Step>
        <Step
          title={
            blockedBy === 'device'
              ? '2. Allow the browser itself (most likely)'
              : '2. Allow the browser itself'
          }
        >
          <li>
            Phone <strong>Settings → Apps → Chrome</strong> (or the browser you use) →{' '}
            <strong>Permissions → Location</strong> → <em>Allow only while using the app</em>, with{' '}
            <em>Use precise location</em> on.
          </li>
          <li>
            Swipe down from the top of the screen and make sure <strong>Location</strong> is on.
          </li>
        </Step>
        <p className="text-xs text-gray-500">
          Using the installed Phoenix app? It uses Chrome&apos;s permission, so the same steps
          apply. Then come back and tap <strong>Allow location</strong>.
        </p>
      </>
    );
  }
  return (
    <>
      <Step title="1. Allow Phoenix in the browser">
        <li>
          Click the icon to the left of the web address → <strong>Site settings</strong> →{' '}
          <strong>Location → Allow</strong>.
        </li>
      </Step>
      <Step title="2. Allow the browser on this computer">
        <li>
          Windows: <strong>Settings → Privacy &amp; security → Location</strong>, turn it on and
          allow your browser.
        </li>
        <li>
          Mac: <strong>System Settings → Privacy &amp; Security → Location Services</strong>, allow
          your browser.
        </li>
      </Step>
    </>
  );
};

export default AutoClockIn;
