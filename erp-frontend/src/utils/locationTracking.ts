/**
 * Office-hours location audit helpers (see components/hr/AutoClockIn.tsx).
 *
 * - sendTrackingEvent: tells the server why readings stop or resume
 *   (closed, backgrounded, returned, logged_out, location_blocked,
 *   location_unavailable). Uses a keepalive request so it still goes out
 *   while the page is being closed (sendBeacon can't carry the login token).
 * - Offline queue: readings taken while the device has no connection are
 *   kept in this browser and uploaded, with their own time, once it's back.
 */
const API_BASE = (import.meta.env.VITE_API_BASE_URL as string) || '/api';
const QUEUE_KEY = 'pendingLocationReadings';
const MAX_QUEUED = 300;

export type TrackingEvent =
  | 'closed'
  | 'backgrounded'
  | 'returned'
  | 'logged_out'
  | 'location_blocked'
  | 'location_unavailable'
  | 'location_retry';

export interface QueuedReading {
  latitude: number;
  longitude: number;
  accuracy?: number;
  taken_at: string;
}

function authHeaders(): Record<string, string> | null {
  const token = sessionStorage.getItem('accessToken');
  if (!token) return null;
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${token}`,
  };
  try {
    const raw = localStorage.getItem('activeBranch');
    const branch = raw ? (JSON.parse(raw) as { id?: number }) : null;
    if (branch?.id) headers['X-Branch-ID'] = String(branch.id);
  } catch {
    /* ignore */
  }
  return headers;
}

export function sendTrackingEvent(event: TrackingEvent, detail?: string): void {
  const headers = authHeaders();
  if (!headers) return;
  try {
    fetch(`${API_BASE}/hr/attendance/tracking-event/`, {
      method: 'POST',
      headers,
      body: JSON.stringify(detail ? { event, detail } : { event }),
      keepalive: true,
    }).catch(() => {});
  } catch {
    /* audit only */
  }
}

function readQueue(): QueuedReading[] {
  try {
    const raw = localStorage.getItem(QUEUE_KEY);
    return raw ? (JSON.parse(raw) as QueuedReading[]) : [];
  } catch {
    return [];
  }
}

function writeQueue(items: QueuedReading[]): void {
  try {
    if (items.length) localStorage.setItem(QUEUE_KEY, JSON.stringify(items.slice(-MAX_QUEUED)));
    else localStorage.removeItem(QUEUE_KEY);
  } catch {
    /* storage full / blocked: drop */
  }
}

export function queueReading(reading: QueuedReading): void {
  writeQueue([...readQueue(), reading]);
}

export function clearQueuedReadings(): void {
  writeQueue([]);
}

let flushing = false;

/** Upload readings taken offline, one upload at a time. Stops at the first network failure. */
export async function flushQueuedReadings(): Promise<void> {
  if (flushing) return;
  const headers = authHeaders();
  if (!headers) return;
  flushing = true;
  try {
    // Take the readings off the queue first, so nothing is sent twice;
    // whatever couldn't be sent goes back on.
    const items = readQueue();
    if (!items.length) return;
    writeQueue([]);
    let i = 0;
    for (; i < items.length; i += 1) {
      try {
        const res = await fetch(`${API_BASE}/hr/attendance/location-ping/`, {
          method: 'POST',
          headers,
          body: JSON.stringify(items[i]),
        });
        // 2xx (stored or deliberately skipped) and 4xx (rejected) are both done with.
        if (res.status >= 500) break;
      } catch {
        break;
      }
    }
    if (i < items.length) writeQueue([...items.slice(i), ...readQueue()]);
  } finally {
    flushing = false;
  }
}

/** Is it office hours now on this device, given the server's HH:MM window? */
export function withinOfficeHours(hours?: { start: string; end: string } | null): boolean {
  if (!hours) return false;
  const now = new Date();
  const hhmm = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
  return hours.start <= hhmm && hhmm < hours.end;
}
