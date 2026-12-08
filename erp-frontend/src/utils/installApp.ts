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
