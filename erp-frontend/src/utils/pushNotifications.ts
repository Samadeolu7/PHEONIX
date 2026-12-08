/**
 * Phone / browser notifications (Web Push). The service worker (public/sw.js)
 * shows them; the server sends every in-app notification to each device the
 * user turned them on for. A device belongs to whoever last logged in on it.
 */
import { api } from '../services/api';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string) || '/api';

export interface PushState {
  /** This browser can do push (service worker + PushManager available). */
  supported: boolean;
  /** iPhone/iPad in Safari: push only works once Phoenix is on the home screen. */
  needsInstall: boolean;
  /** Push keys are configured on the server. */
  serverEnabled: boolean;
  permission: 'default' | 'granted' | 'denied' | 'unsupported';
  /** This device is registered for the signed-in user. */
  subscribed: boolean;
}

const isIos = () =>
  /iphone|ipad|ipod/i.test(navigator.userAgent) ||
  (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

const isStandalone = () =>
  window.matchMedia?.('(display-mode: standalone)').matches ||
  (navigator as unknown as { standalone?: boolean }).standalone === true;

const browserSupportsPush = () =>
  'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

function keyToBytes(base64url: string): Uint8Array {
  const padded = (base64url + '='.repeat((4 - (base64url.length % 4)) % 4))
    .replace(/-/g, '+')
    .replace(/_/g, '/');
  const raw = atob(padded);
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}

async function registration(): Promise<ServiceWorkerRegistration | null> {
  if (!browserSupportsPush()) return null;
  const existing = await navigator.serviceWorker.getRegistration();
  if (!existing) return null;
  return navigator.serviceWorker.ready;
}

async function currentSubscription(): Promise<PushSubscription | null> {
  const reg = await registration();
  return reg ? reg.pushManager.getSubscription() : null;
}

interface PushConfig {
  enabled: boolean;
  public_key: string | null;
  subscribed: boolean;
}

function getConfig(endpoint?: string): Promise<PushConfig> {
  const qs = endpoint ? `?endpoint=${encodeURIComponent(endpoint)}` : '';
  return api.get(`/notifications/push/config/${qs}`);
}

export async function getPushState(): Promise<PushState> {
  const needsInstall = isIos() && !isStandalone();
  const reg = await registration().catch(() => null);
  if (!reg) {
    return {
      supported: false,
      needsInstall,
      serverEnabled: false,
      permission: 'unsupported',
      subscribed: false,
    };
  }
  const sub = await reg.pushManager.getSubscription();
  const cfg = await getConfig(sub?.endpoint);
  return {
    supported: true,
    needsInstall,
    serverEnabled: cfg.enabled,
    permission: Notification.permission,
    subscribed: !!sub && cfg.subscribed,
  };
}

async function register(sub: PushSubscription): Promise<void> {
  await api.post('/notifications/push/subscribe/', sub.toJSON());
}

/** Ask permission (must be called from a tap) and register this device. */
export async function enablePush(): Promise<void> {
  const reg = await registration();
  if (!reg) throw new Error('Notifications are not available in this browser.');
  const cfg = await getConfig();
  if (!cfg.enabled || !cfg.public_key) throw new Error('Notifications are not set up yet.');
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') {
    throw new Error('Notifications were not allowed. You can allow them in your browser settings.');
  }
  let sub = await reg.pushManager.getSubscription();
  if (!sub) {
    sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: keyToBytes(cfg.public_key),
    });
  }
  await register(sub);
}

export async function disablePush(): Promise<void> {
  const sub = await currentSubscription();
  if (!sub) return;
  await api.post('/notifications/push/unsubscribe/', { endpoint: sub.endpoint }).catch(() => {});
  await sub.unsubscribe().catch(() => {});
}

export function sendTestPush(): Promise<{ sent: number }> {
  return api.post('/notifications/push/test/', {});
}

/**
 * After login: if notifications are already allowed on this device, make
 * sure it's registered to the person now logged in.
 */
export async function syncPushSubscription(): Promise<void> {
  if (!browserSupportsPush() || Notification.permission !== 'granted') return;
  const sub = await currentSubscription();
  if (!sub) return;
  const cfg = await getConfig(sub.endpoint);
  if (cfg.enabled && !cfg.subscribed) await register(sub);
}

/**
 * On logout: stop this device getting the leaving user's notifications.
 * Reads the token now (logout clears it straight after) and finishes in the
 * background.
 */
export function forgetPushOnLogout(): void {
  const token = sessionStorage.getItem('accessToken');
  if (!token || !browserSupportsPush()) return;
  currentSubscription()
    .then(sub => {
      if (!sub) return;
      return fetch(`${API_BASE}/notifications/push/unsubscribe/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ endpoint: sub.endpoint }),
        keepalive: true,
      });
    })
    .catch(() => {});
}
