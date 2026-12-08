import * as React from 'react';

import ReactDOM from 'react-dom/client';
import './index.css';
import { BRAND } from './constants/brand';

const favicon = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
if (favicon) favicon.href = BRAND.logoUrl;

// The customer portal is a completely separate app: staff code (auth
// providers, token refresh, interceptors) is never loaded for /portal/*.
const isPortal =
  window.location.pathname === '/portal' || window.location.pathname.startsWith('/portal/');

const Root = React.lazy(() => (isPortal ? import('./portal/PortalApp') : import('./App')));

if (!isPortal) document.title = `${BRAND.systemLabel} — ${BRAND.companyName}`;

// Installable app: the service worker (public/sw.js) only adds an offline
// page; it caches nothing else. The browser's install prompt can fire
// before React mounts, so keep it for InstallAppPrompt.
if (!isPortal && 'serviceWorker' in navigator && import.meta.env.PROD) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  });
}
window.addEventListener('beforeinstallprompt', e => {
  e.preventDefault();
  (window as unknown as { __installPrompt?: Event }).__installPrompt = e;
  window.dispatchEvent(new Event('phoenix:installable'));
});

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <React.Suspense fallback={null}>
      <Root />
    </React.Suspense>
  </React.StrictMode>
);
