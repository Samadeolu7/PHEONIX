import React, { useEffect, useState } from 'react';
import { Download, EllipsisVertical, LogOut, Share, Smartphone } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useMyClockStatus } from '../../hooks/useClock';
import {
  BeforeInstallPromptEvent,
  isAndroid,
  isAndroidDesktopMode,
  isIos,
  isMobileDevice,
  isStandalone,
  storedPrompt,
} from '../../utils/installApp';

/** Safari on iPhone/iPad (other iOS browsers can't add to the home screen reliably). */
const isIosSafari = () => isIos() && !/crios|fxios|edgios|opios|gsa\//i.test(navigator.userAgent);

/** Chrome / Samsung Internet / Edge on Android: browsers that can install Phoenix. */
const isAndroidInstallBrowser = () =>
  isAndroid() &&
  /chrome|samsungbrowser|edga/i.test(navigator.userAgent) &&
  !/; wv\)|opr\/|firefox/i.test(navigator.userAgent);

/**
 * On a phone or tablet, staff must use Phoenix as the installed app, not in
 * the browser: attendance and the office-hours location log depend on it
 * being opened like an app. Until then a full-screen "Install Phoenix to
 * continue" screen covers everything, with the install button or the steps
 * for their phone. Directors / admins (tracking_exempt) and anyone without a
 * staff profile are let through; computers are never blocked.
 */
const InstallRequiredGate: React.FC = () => {
  const { isAuthenticated, logout } = useAuth();
  const mobile = isMobileDevice();
  const [standalone, setStandalone] = useState(isStandalone);
  const [prompt, setPrompt] = useState<BeforeInstallPromptEvent | null>(storedPrompt);
  const [justInstalled, setJustInstalled] = useState(false);
  const { data: status } = useMyClockStatus(isAuthenticated && mobile && !standalone);

  useEffect(() => {
    const onInstallable = () => setPrompt(storedPrompt());
    const onInstalled = () => setJustInstalled(true);
    const mq = window.matchMedia?.('(display-mode: standalone)');
    const onMode = () => setStandalone(isStandalone());
    window.addEventListener('phoenix:installable', onInstallable);
    window.addEventListener('appinstalled', onInstalled);
    mq?.addEventListener?.('change', onMode);
    return () => {
      window.removeEventListener('phoenix:installable', onInstallable);
      window.removeEventListener('appinstalled', onInstalled);
      mq?.removeEventListener?.('change', onMode);
    };
  }, []);

  // Only gate once we know this is a staff member who isn't exempt; a
  // missing staff profile (404) or a failed check never locks anyone out.
  if (!isAuthenticated || !mobile || standalone || !status || status.tracking_exempt) {
    return null;
  }

  const install = async () => {
    if (!prompt) return;
    await prompt.prompt();
    const choice = await prompt.userChoice.catch(() => null);
    (window as unknown as { __installPrompt?: Event }).__installPrompt = undefined;
    setPrompt(null);
    if (choice?.outcome === 'accepted') setJustInstalled(true);
  };

  const ios = isIos();
  let body: React.ReactNode;
  if (justInstalled) {
    body = (
      <p>
        Installed. Close this browser tab and open <strong>KTIL ERP</strong> from your home screen.
      </p>
    );
  } else if (prompt) {
    body = (
      <button
        type="button"
        onClick={install}
        className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-[#b79758] px-4 py-3 text-base font-semibold text-[#0a1857]"
      >
        <Download className="h-5 w-5" /> Install Phoenix
      </button>
    );
  } else if (ios && !isIosSafari()) {
    body = (
      <p>
        Open this page in <strong>Safari</strong> (copy the address and paste it there), then tap{' '}
        <Share className="inline h-4 w-4" aria-label="Share" /> <strong>Share</strong> →{' '}
        <strong>Add to Home Screen</strong> → <strong>Add</strong>.
      </p>
    );
  } else if (ios) {
    body = (
      <ol className="list-decimal space-y-1 pl-5 text-left">
        <li>
          Tap <Share className="inline h-4 w-4" aria-label="Share" /> <strong>Share</strong> at the
          bottom (or top) of Safari.
        </li>
        <li>
          Scroll down and tap <strong>Add to Home Screen</strong>, then <strong>Add</strong>.
        </li>
        <li>
          Open <strong>KTIL ERP</strong> from your home screen and log in there.
        </li>
      </ol>
    );
  } else if (!isAndroidInstallBrowser()) {
    body = (
      <p>
        This browser can&apos;t install Phoenix. Open this page in <strong>Chrome</strong>, then tap{' '}
        <strong>Install</strong> when asked (or <EllipsisVertical className="inline h-4 w-4" /> →{' '}
        <strong>Install app</strong>).
      </p>
    );
  } else {
    body = (
      <ol className="list-decimal space-y-1 pl-5 text-left">
        <li>
          If <strong>KTIL ERP</strong> is already on your home screen, open it from there.
        </li>
        <li>
          Otherwise tap <EllipsisVertical className="inline h-4 w-4" aria-label="Menu" /> at the top
          right, then <strong>Install app</strong> (or <strong>Add to Home screen</strong> →{' '}
          <strong>Install</strong>).
        </li>
        <li>Open KTIL ERP from your home screen and log in there.</li>
      </ol>
    );
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="install-required-title"
      className="fixed inset-0 z-[10002] flex items-center justify-center overflow-y-auto bg-[#0a1857] p-4 text-white"
    >
      <div className="w-full max-w-sm text-center">
        <img src="/pwa-192.png" alt="" className="mx-auto h-20 w-20 rounded-2xl" />
        <h1 id="install-required-title" className="mt-4 text-xl font-bold">
          Install Phoenix to continue
        </h1>
        <p className="mt-2 text-sm text-blue-100">
          On a phone, Phoenix must be used as the installed app, not in the browser. Your clock-in
          and office-hours attendance depend on it.
        </p>
        <div className="mt-5 rounded-xl bg-white/10 p-4 text-sm leading-relaxed">{body}</div>
        {isAndroidDesktopMode() && !justInstalled && (
          <p className="mt-3 text-xs text-amber-200">
            &quot;Desktop site&quot; is on in this browser. Turn it off first (⋮ → untick{' '}
            <strong>Desktop site</strong>) so the install option shows.
          </p>
        )}
        <p className="mt-4 flex items-center justify-center gap-1 text-xs text-blue-200">
          <Smartphone className="h-3.5 w-3.5" /> Using a computer instead? Phoenix works normally
          there.
        </p>
        <button
          type="button"
          onClick={() => logout()}
          className="mt-6 inline-flex items-center gap-1 text-sm text-blue-100 underline"
        >
          <LogOut className="h-4 w-4" /> Log out
        </button>
      </div>
    </div>
  );
};

export default InstallRequiredGate;
