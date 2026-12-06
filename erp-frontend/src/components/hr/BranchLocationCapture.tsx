import React, { useState } from 'react';
import { Crosshair, Loader2, MapPin } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { branchService } from '../../services/branchService';
import { getDevicePosition } from '../../utils/geolocation';
import { useToast } from '../../contexts/ToastContext';

interface Props {
  branchId: number;
  branchName: string;
}

/** Best accuracy the server accepts for an office location (meters). */
const MAX_ACCURACY_M = 100;

/**
 * Shown to staff at a branch whose director has asked them to record the
 * office's exact location. One tap reads a precise GPS fix and saves it
 * as the point everyone at this branch clocks in against.
 */
const BranchLocationCapture: React.FC<Props> = ({ branchId, branchName }) => {
  const queryClient = useQueryClient();
  const { success, error: showError } = useToast();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const capture = async () => {
    setMessage(null);
    setBusy(true);
    try {
      // Give the phone time to settle on a precise GPS fix.
      const pos = await getDevicePosition({ maxWaitMs: 20000, goodEnoughM: 15 });
      if (pos.accuracy > MAX_ACCURACY_M) {
        setMessage(
          `Your location is only accurate to about ±${Math.round(pos.accuracy)} m (needs ±${MAX_ACCURACY_M} m or better). ` +
            'Turn on GPS / high-accuracy location, stand near a window inside the office, wait a moment and try again.'
        );
        return;
      }
      await branchService.captureLocation(branchId, pos);
      queryClient.invalidateQueries({ queryKey: ['my-clock-status'] });
      queryClient.invalidateQueries({ queryKey: ['branches'] });
      success(`${branchName}'s location saved (±${Math.round(pos.accuracy)} m). Thank you!`);
    } catch (e) {
      const err = e as { details?: { error?: string; detail?: string }; message?: string };
      const text =
        err?.details?.error ||
        err?.details?.detail ||
        err?.message ||
        'Could not save the location';
      setMessage(text);
      showError(text);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mb-4 sm:mb-6 rounded-lg border-2 border-blue-300 bg-blue-50 p-4">
      <div className="flex items-start gap-3">
        <MapPin className="h-5 w-5 text-blue-600 flex-shrink-0 mt-0.5" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold text-blue-900 text-sm sm:text-base">
            Record {branchName}&apos;s office location
          </p>
          <p className="mt-1 text-xs sm:text-sm text-blue-800">
            You&apos;ve been asked to set the exact location everyone at this branch clocks in
            against. Stand <strong>inside the office</strong> with location / GPS turned on, then
            tap the button. It can take up to 20 seconds.
          </p>
          <button
            type="button"
            onClick={capture}
            disabled={busy}
            className="mt-3 w-full sm:w-auto inline-flex items-center justify-center gap-2 px-4 py-3 rounded-lg bg-blue-600 text-white font-medium hover:bg-blue-700 disabled:opacity-60 touch-manipulation"
            style={{ minHeight: '48px' }}
          >
            {busy ? (
              <Loader2 className="h-5 w-5 animate-spin" />
            ) : (
              <Crosshair className="h-5 w-5" />
            )}
            {busy ? 'Getting precise location…' : "Capture this branch's location"}
          </button>
          {message && <p className="mt-2 text-xs sm:text-sm text-red-700">{message}</p>}
        </div>
      </div>
    </div>
  );
};

export default BranchLocationCapture;
