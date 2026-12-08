import React, { useEffect, useState } from 'react';
import { Download, Share, X } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

const DISMISS_KEY = 'installBannerDismissedAt';
const DISMISS_FOR_MS = 3 * 24 * 60 * 60 * 1000;

const isStandalone = () =>
  window.matchMedia?.('(display-mode: standalone)').matches ||
  (navigator as unknown as { standalone?: boolean }).standalone === true;

const isIos = () =>
  /iphone|ipad|ipod/i.test(navigator.userAgent) ||
  (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

const isPhone = () => window.matchMedia?.('(max-width: 768px)').matches || isIos();

const storedPrompt = () =>
  (window as unknown as { __installPrompt?: BeforeInstallPromptEvent }).__installPrompt || null;

/**
 * "Install Phoenix" — puts the web app on the phone's home screen so staff
 * open it like an app (and can get notifications on their phone). Android /
 * desktop Chrome show the browser's install prompt; iPhone gets the Share →
 * Add to Home Screen steps. Hidden once installed.
 *
 * variant="card": always shown (e.g. on the Clock In / Out page).
 * variant="banner": a small bar at the bottom on phones, dismissible for a few days.
 */
const InstallAppPrompt: React.FC<{ variant?: 'card' | 'banner' }> = ({ variant = 'card' }) => {
  const { isAuthenticated } = useAuth();
  const [prompt, setPrompt] = useState<BeforeInstallPromptEvent | null>(storedPrompt);
  const [installed, setInstalled] = useState(isStandalone);
  const [showIosSteps, setShowIosSteps] = useState(false);
  const [dismissed, setDismissed] = useState(() => {
    try {
      const at = Number(localStorage.getItem(DISMISS_KEY) || 0);
      return Date.now() - at < DISMISS_FOR_MS;
    } catch {
      return false;
    }
  });

  useEffect(() => {
    const onInstallable = () => setPrompt(storedPrompt());
    const onInstalled = () => setInstalled(true);
    window.addEventListener('phoenix:installable', onInstallable);
    window.addEventListener('appinstalled', onInstalled);
    return () => {
      window.removeEventListener('phoenix:installable', onInstallable);
      window.removeEventListener('appinstalled', onInstalled);
    };
  }, []);

  const ios = isIos();
  if (installed || (!prompt && !ios)) return null;
  if (variant === 'banner' && (dismissed || !isPhone() || !isAuthenticated)) return null;

  const install = async () => {
    if (prompt) {
      await prompt.prompt();
      const choice = await prompt.userChoice.catch(() => null);
      if (choice?.outcome === 'accepted') setInstalled(true);
      (window as unknown as { __installPrompt?: Event }).__installPrompt = undefined;
      setPrompt(null);
    } else {
      setShowIosSteps(s => !s);
    }
  };

  const dismiss = () => {
    try {
      localStorage.setItem(DISMISS_KEY, String(Date.now()));
    } catch {
      /* ignore */
    }
    setDismissed(true);
  };

  const iosSteps = (
    <p className="mt-2 flex flex-wrap items-center gap-1 text-xs">
      In Safari tap <Share className="inline h-4 w-4" aria-label="Share" /> <strong>Share</strong>,
      then <strong>Add to Home Screen</strong>, then <strong>Add</strong>.
    </p>
  );

  if (variant === 'banner') {
    return (
      <div className="fixed inset-x-0 bottom-0 z-[9000] border-t border-blue-900 bg-[#0a1857] px-4 py-3 text-white shadow-lg">
        <div className="mx-auto flex max-w-3xl items-start gap-3">
          <img src="/pwa-192.png" alt="" className="h-10 w-10 flex-shrink-0 rounded-lg" />
          <div className="min-w-0 flex-1 text-sm">
            <p className="font-semibold">Install the Phoenix app</p>
            <p className="text-xs text-blue-100">
              Open it from your home screen and get notifications on this phone.
            </p>
            {showIosSteps && iosSteps}
          </div>
          <button
            type="button"
            onClick={install}
            className="rounded-lg bg-[#b79758] px-3 py-2 text-sm font-semibold text-[#0a1857]"
          >
            {prompt ? 'Install' : 'How?'}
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

  return (
    <div className="mb-4 rounded-lg border border-blue-200 bg-white p-4">
      <div className="flex items-start gap-3">
        <img src="/pwa-192.png" alt="" className="h-10 w-10 flex-shrink-0 rounded-lg" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-gray-900">Install Phoenix on this device</p>
          <p className="mt-0.5 text-xs text-gray-600">
            Open Phoenix like an app from your home screen, so it&apos;s quicker to clock in and you
            get notifications on your phone.
          </p>
          {showIosSteps && <div className="text-gray-700">{iosSteps}</div>}
          <button
            type="button"
            onClick={install}
            className="mt-3 inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
          >
            <Download className="h-4 w-4" />
            {prompt ? 'Install app' : 'Show me how'}
          </button>
        </div>
      </div>
    </div>
  );
};

export default InstallAppPrompt;
