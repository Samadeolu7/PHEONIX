/** Helpers for installing Phoenix as an app (PWA). */
export interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

export const isStandalone = () =>
  window.matchMedia?.('(display-mode: standalone)').matches ||
  window.matchMedia?.('(display-mode: fullscreen)').matches ||
  (navigator as unknown as { standalone?: boolean }).standalone === true;

export const isIos = () =>
  /iphone|ipad|ipod/i.test(navigator.userAgent) ||
  (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

export const isPhone = () => window.matchMedia?.('(max-width: 768px)').matches || isIos();

export const storedPrompt = () =>
  (window as unknown as { __installPrompt?: BeforeInstallPromptEvent }).__installPrompt || null;

const ua = () => navigator.userAgent;
const touch = () =>
  (navigator.maxTouchPoints || 0) > 0 && !!window.matchMedia?.('(pointer: coarse)').matches;
const uaDataPlatform = () =>
  (navigator as unknown as { userAgentData?: { platform?: string } }).userAgentData?.platform || '';

/**
 * An Android phone/tablet using "Desktop site": the browser then claims to be
 * a Linux computer, so spot it by the touch screen.
 */
export const isAndroidDesktopMode = () =>
  !/android/i.test(ua()) &&
  (uaDataPlatform() === 'Android' || (/linux|x11/i.test(ua()) && touch()));

export const isAndroid = () => /android/i.test(ua()) || isAndroidDesktopMode();

/** iPhone/iPad asking for the desktop site reports a Mac; isIos() covers it. */
export const isIosDesktopMode = () => isIos() && !/iphone|ipad|ipod/i.test(ua());

/** A phone or tablet (not a computer, however narrow its window), desktop mode included. */
export const isMobileDevice = () => isIos() || isAndroid() || /mobile|tablet/i.test(ua());

/** Which browser this is, for the location audit trail. */
export const browserName = () => {
  const u = ua();
  if (/PHX\//.test(u)) return 'Phoenix Browser (Transsion)';
  if (/SamsungBrowser/i.test(u)) return 'Samsung Internet';
  if (/OPR\/|Opera/i.test(u)) return 'Opera';
  if (/EdgA|EdgiOS|Edg\//i.test(u)) return 'Edge';
  if (/Firefox|FxiOS/i.test(u)) return 'Firefox';
  if (/CriOS|Chrome/i.test(u)) return 'Chrome';
  if (/Safari/i.test(u)) return 'Safari';
  return 'another browser';
};

/** e.g. "Chrome on Android · Desktop site on · in the browser". */
export const describeDevice = () => {
  const os = isIos()
    ? 'iPhone/iPad'
    : isAndroid()
      ? 'Android'
      : /windows/i.test(ua())
        ? 'Windows'
        : /mac/i.test(ua())
          ? 'Mac'
          : 'computer';
  const parts = [`${browserName()} on ${os}`];
  if (isAndroidDesktopMode() || isIosDesktopMode()) parts.push('Desktop site on');
  parts.push(isStandalone() ? 'installed app' : 'in the browser');
  return parts.join(' · ');
};
