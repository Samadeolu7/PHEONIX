import React, { useCallback, useEffect, useState } from 'react';
import { Bell, BellOff, Loader2, X } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../../contexts/ToastContext';
import {
  disablePush,
  enablePush,
  getPushState,
  PushState,
  sendTestPush,
  syncPushSubscription,
} from '../../utils/pushNotifications';

const DISMISS_KEY = 'pushBannerDismissedAt';
const DISMISS_FOR_MS = 3 * 24 * 60 * 60 * 1000;

const isStandalone = () =>
  window.matchMedia?.('(display-mode: standalone)').matches ||
  (navigator as unknown as { standalone?: boolean }).standalone === true;

/**
 * Phone notifications for Phoenix.
 *
 * variant="card" (Clock In / Out page): turn notifications on or off for this
 * device and send a test. On an iPhone not yet installed, explains that
 * Phoenix must be added to the home screen first.
 * variant="banner" (app-wide): once Phoenix is installed, a bar asking to
 * turn notifications on, until they're on or it's dismissed. Also makes sure
 * a device that already allowed them is registered to whoever logs in.
 */
const PushNotificationsPrompt: React.FC<{ variant?: 'card' | 'banner' }> = ({
  variant = 'card',
}) => {
  const { isAuthenticated, user } = useAuth();
  const { success, error: showError } = useToast();
  const [state, setState] = useState<PushState | null>(null);
  const [busy, setBusy] = useState(false);
  const [dismissed, setDismissed] = useState(() => {
    try {
      return Date.now() - Number(localStorage.getItem(DISMISS_KEY) || 0) < DISMISS_FOR_MS;
    } catch {
      return false;
    }
  });

  const refresh = useCallback(() => {
    getPushState()
      .then(setState)
      .catch(() => setState(null));
  }, []);

  useEffect(() => {
    if (!isAuthenticated || !user?.id) {
      setState(null);
      return;
    }
    if (variant === 'banner') {
      syncPushSubscription()
        .catch(() => {})
        .finally(refresh);
    } else {
      refresh();
    }
  }, [isAuthenticated, user?.id, variant, refresh]);

  const turnOn = async () => {
    setBusy(true);
    try {
      await enablePush();
      success('Notifications are on for this device.');
      sendTestPush().catch(() => {});
    } catch (e) {
      showError((e as Error)?.message || 'Could not turn on notifications.');
    } finally {
      setBusy(false);
      refresh();
    }
  };

  const turnOff = async () => {
    setBusy(true);
    try {
      await disablePush();
      success('Notifications are off for this device.');
    } finally {
      setBusy(false);
      refresh();
    }
  };

  const test = async () => {
    setBusy(true);
    try {
      const r = await sendTestPush();
      if (r.sent) success('Test notification sent. It should appear in a few seconds.');
      else showError('No device received it. Try turning notifications off and on again.');
    } catch (e) {
      showError((e as Error)?.message || 'Could not send a test notification.');
    } finally {
      setBusy(false);
    }
  };

  if (!isAuthenticated || !state) return null;

  if (variant === 'banner') {
    if (
      dismissed ||
      !isStandalone() ||
      !state.supported ||
      !state.serverEnabled ||
      state.permission !== 'default'
    ) {
      return null;
    }
    const dismiss = () => {
      try {
        localStorage.setItem(DISMISS_KEY, String(Date.now()));
      } catch {
        /* ignore */
      }
      setDismissed(true);
    };
    return (
      <div className="fixed inset-x-0 bottom-0 z-[9000] border-t border-blue-900 bg-[#0a1857] px-4 py-3 text-white shadow-lg">
        <div className="mx-auto flex max-w-3xl items-center gap-3">
          <Bell className="h-6 w-6 flex-shrink-0 text-[#b79758]" />
          <p className="min-w-0 flex-1 text-sm">
            <span className="font-semibold">Turn on notifications</span>
            <span className="block text-xs text-blue-100">
              Get approvals and messages on this phone, even when Phoenix is closed.
            </span>
          </p>
          <button
            type="button"
            onClick={turnOn}
            disabled={busy}
            className="rounded-lg bg-[#b79758] px-3 py-2 text-sm font-semibold text-[#0a1857] disabled:opacity-60"
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Turn on'}
          </button>
          <button
            type="button"
            onClick={dismiss}
            aria-label="Not now"
            className="p-1 text-blue-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>
    );
  }

  // Card
  if (!state.supported) {
    if (!state.needsInstall) return null;
    return (
      <div className="mb-4 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-700">
        <p className="flex items-center gap-2 font-semibold text-gray-900">
          <Bell className="h-4 w-4" /> Notifications on iPhone
        </p>
        <p className="mt-1 text-xs text-gray-600">
          Add Phoenix to your home screen first (see above), open it from there, then turn on
          notifications on this page.
        </p>
      </div>
    );
  }
  if (!state.serverEnabled) return null;

  return (
    <div className="mb-4 rounded-lg border border-gray-200 bg-white p-4">
      <div className="flex items-start gap-3">
        {state.subscribed ? (
          <Bell className="mt-0.5 h-5 w-5 flex-shrink-0 text-green-600" />
        ) : (
          <BellOff className="mt-0.5 h-5 w-5 flex-shrink-0 text-gray-400" />
        )}
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-gray-900">
            {state.subscribed
              ? 'Notifications are on for this device'
              : 'Get notifications on this device'}
          </p>
          <p className="mt-0.5 text-xs text-gray-600">
            {state.permission === 'denied'
              ? 'Notifications are blocked for Phoenix here. Allow them in your browser or phone settings (Site settings → Notifications), then come back.'
              : state.subscribed
                ? 'Approvals, messages and other Phoenix notifications pop up here even when Phoenix is closed.'
                : 'Approvals, messages and other Phoenix notifications will pop up here even when Phoenix is closed.'}
          </p>
          {state.permission !== 'denied' && (
            <div className="mt-3 flex flex-wrap gap-2">
              {state.subscribed ? (
                <>
                  <button
                    type="button"
                    onClick={test}
                    disabled={busy}
                    className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-60"
                  >
                    Send a test
                  </button>
                  <button
                    type="button"
                    onClick={turnOff}
                    disabled={busy}
                    className="rounded-lg px-3 py-1.5 text-sm font-medium text-gray-600 hover:text-gray-900 disabled:opacity-60"
                  >
                    Turn off
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  onClick={turnOn}
                  disabled={busy}
                  className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-60"
                >
                  {busy ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Bell className="h-4 w-4" />
                  )}
                  Turn on notifications
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default PushNotificationsPrompt;
