import React, { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, ExternalLink, Loader2 } from 'lucide-react';
import { branchService, Branch } from '../../services/branchService';
import { useToast } from '../../hooks/useToast';

interface Props {
  branch: Branch;
  /** Called with the updated branch after a reading is made the office point. */
  onPointChanged: (branch: Branch) => void;
}

/** Readings far from the chosen point are probably from someone not at the branch. */
const FAR_M = 300;

/**
 * Director/admin view of the readings staff sent for a branch's capture
 * request: who, how precise, how far from the current point, and a way to
 * make any of them the office point instead.
 */
const BranchLocationReadings: React.FC<Props> = ({ branch, onPointChanged }) => {
  const queryClient = useQueryClient();
  const { success, error: showError } = useToast();
  const [using, setUsing] = useState<number | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: [
      'branch-location-readings',
      branch.id,
      branch.location_readings_count,
      branch.latitude,
    ],
    queryFn: () => branchService.getLocationReadings(branch.id),
    refetchInterval: branch.location_capture_open ? 30000 : false,
  });

  const readings = data?.readings || [];
  const stillToSend = data?.still_to_send || [];
  const pendingList =
    branch.location_capture_open && !isLoading ? (
      <p className="mt-2 text-xs text-gray-600">
        {stillToSend.length === 0 ? (
          'Everyone working at this branch has sent a reading.'
        ) : (
          <>
            <span className="font-medium">Still to send ({stillToSend.length}):</span>{' '}
            {stillToSend.map((p, i) => (
              <span key={p.id}>
                {i > 0 && ', '}
                {p.name}
                {p.temporary && <span className="text-gray-400"> (temporary)</span>}
              </span>
            ))}
            . They are asked as soon as they open Phoenix while working in this branch.
          </>
        )}
      </p>
    ) : null;

  if (isLoading || readings.length === 0) {
    return branch.location_capture_open ? (
      <>
        <p className="mt-2 text-xs text-gray-500">No readings received yet.</p>
        {pendingList}
      </>
    ) : null;
  }

  const chooseReading = async (id: number) => {
    setUsing(id);
    try {
      const updated = await branchService.chooseLocationReading(branch.id, id);
      onPointChanged(updated);
      queryClient.invalidateQueries({ queryKey: ['branches'] });
      queryClient.invalidateQueries({ queryKey: ['branch-location-readings', branch.id] });
      success(`Office location for ${branch.name} updated`);
    } catch (e) {
      const err = e as { details?: { error?: string; detail?: string }; message?: string };
      showError(
        err?.details?.error || err?.details?.detail || err?.message || 'Failed to use reading'
      );
    } finally {
      setUsing(null);
    }
  };

  return (
    <>
      <div className="mt-3 overflow-x-auto rounded-lg border">
        <table className="w-full text-xs sm:text-sm">
          <thead className="bg-gray-50 text-gray-500">
            <tr>
              <th className="px-3 py-2 text-left font-medium">Sent by</th>
              <th className="px-3 py-2 text-left font-medium">Accuracy</th>
              <th className="px-3 py-2 text-left font-medium">From current point</th>
              <th className="px-3 py-2 text-left font-medium">When</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {readings.map(r => {
              const far =
                r.distance_from_point_meters != null && r.distance_from_point_meters > FAR_M;
              return (
                <tr key={r.id} className={`border-t ${r.is_current_point ? 'bg-green-50' : ''}`}>
                  <td className="px-3 py-2 whitespace-nowrap">{r.user_name}</td>
                  <td className="px-3 py-2 whitespace-nowrap">±{r.accuracy_meters} m</td>
                  <td
                    className={`px-3 py-2 whitespace-nowrap ${far ? 'text-red-700 font-medium' : ''}`}
                  >
                    {r.distance_from_point_meters == null
                      ? '—'
                      : `${r.distance_from_point_meters} m`}
                    {far && ' · probably not at the branch'}
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-gray-500">
                    {new Date(r.created_at).toLocaleString([], {
                      day: 'numeric',
                      month: 'short',
                      hour: '2-digit',
                      minute: '2-digit',
                    })}
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-right">
                    <a
                      href={`https://www.google.com/maps?q=${r.latitude},${r.longitude}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="mr-3 inline-flex items-center gap-1 text-blue-600 hover:underline"
                    >
                      Map <ExternalLink className="h-3 w-3" />
                    </a>
                    {r.is_current_point ? (
                      <span className="inline-flex items-center gap-1 text-green-700">
                        <CheckCircle2 className="h-4 w-4" /> In use
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => chooseReading(r.id)}
                        disabled={using !== null}
                        className="inline-flex items-center gap-1 font-medium text-blue-700 hover:underline disabled:opacity-50"
                      >
                        {using === r.id && <Loader2 className="h-3 w-3 animate-spin" />}
                        Use this
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {pendingList}
    </>
  );
};

export default BranchLocationReadings;
