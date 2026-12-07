import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { LogOut } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { branchService } from '../../services/branchService';
import BranchLocationCapture from './BranchLocationCapture';

/**
 * While a director/admin has an open "capture the office location" request
 * for the branch a staff member is working in, and that staff member hasn't
 * sent a reading yet, this covers the whole app: the only things they can
 * do are record the location or log out. It lifts as soon as their reading
 * is saved, or when the director closes the request (checked every minute
 * and whenever the tab regains focus). Directors/admins are never held.
 */
const LocationCaptureGate: React.FC = () => {
  const { isAuthenticated, logout } = useAuth();

  const { data } = useQuery({
    queryKey: ['location-capture-status'],
    queryFn: () => branchService.getLocationCaptureStatus(),
    enabled: isAuthenticated,
    refetchInterval: 60000,
    refetchOnWindowFocus: true,
    retry: false,
    staleTime: 0,
  });

  if (!isAuthenticated || !data?.required || !data.branch) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="location-capture-title"
      className="fixed inset-0 z-[10000] flex items-center justify-center bg-gray-900/80 p-4 overflow-y-auto"
    >
      <div className="w-full max-w-lg rounded-xl bg-white shadow-2xl">
        <div className="border-b px-5 py-4">
          <h2 id="location-capture-title" className="text-lg font-semibold text-gray-900">
            Action needed before you continue
          </h2>
          <p className="mt-1 text-sm text-gray-600">
            Phoenix is unavailable until you record {data.branch.name}&apos;s office location, or
            until management closes this request.
          </p>
        </div>
        <div className="bg-blue-50 px-5 py-5">
          <BranchLocationCapture branchId={data.branch.id} branchName={data.branch.name} plain />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t px-5 py-3 text-xs text-gray-500">
          <span>Not at {data.branch.name} today? Do this when you are, or ask your manager.</span>
          <button
            type="button"
            onClick={() => logout()}
            className="inline-flex items-center gap-1 font-medium text-gray-700 hover:text-gray-900"
          >
            <LogOut className="h-4 w-4" /> Log out
          </button>
        </div>
      </div>
    </div>
  );
};

export default LocationCaptureGate;
