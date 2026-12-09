// Write-off request detail page
import React, { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle,
  Clock,
  LucideIcon,
  Trash2,
  XCircle,
} from 'lucide-react';
import { EntityLink } from '../../components/entities';
import { inventoryService, WriteOffStatus } from '../../services/inventoryService';
import { formatCurrency } from '../../utils/formatters';
import { usePermission } from '../../hooks/usePermissions';

const STATUS_CONFIG: Record<WriteOffStatus, { label: string; cls: string; Icon: LucideIcon }> = {
  pending: { label: 'Pending', cls: 'bg-yellow-50 text-yellow-700', Icon: Clock },
  approved: { label: 'Approved', cls: 'bg-blue-50 text-blue-700', Icon: CheckCircle },
  rejected: { label: 'Rejected', cls: 'bg-red-50 text-red-700', Icon: XCircle },
  executed: { label: 'Executed', cls: 'bg-green-50 text-green-700', Icon: CheckCircle },
};

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <dt className="text-gray-500">{label}</dt>
    <dd className="text-gray-900">{children || '—'}</dd>
  </div>
);

const formatDateTime = (value: string | null | undefined) =>
  value ? new Date(value).toLocaleString() : '';

type ActionType = 'approve' | 'reject' | 'execute';

const WriteOffDetailPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { hasPageAccess } = usePermission();
  const canApprove = hasPageAccess('inventory', 'write-offs', 'approve');
  const canExecute = hasPageAccess('inventory', 'write-offs', 'create');
  const { id } = useParams<{ id: string }>();
  const [modalType, setModalType] = useState<ActionType | null>(null);
  const [actionNotes, setActionNotes] = useState('');
  const [actionError, setActionError] = useState<string | null>(null);

  const {
    data: request,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['write-off', id],
    queryFn: () => inventoryService.getWriteOff(Number(id)),
    enabled: Boolean(id),
  });

  const approveMutation = useMutation({
    mutationFn: ({ id, notes }: { id: number; notes: string }) =>
      inventoryService.approveWriteOff(id, notes),
  });
  const rejectMutation = useMutation({
    mutationFn: ({ id, notes }: { id: number; notes: string }) =>
      inventoryService.rejectWriteOff(id, notes),
  });
  const executeMutation = useMutation({
    mutationFn: (id: number) => inventoryService.executeWriteOff(id),
  });
  const isPending =
    approveMutation.isPending || rejectMutation.isPending || executeMutation.isPending;

  const openModal = (type: ActionType) => {
    setModalType(type);
    setActionNotes('');
    setActionError(null);
  };
  const closeModal = () => setModalType(null);

  const handleAction = async () => {
    if (!request || !modalType) return;
    setActionError(null);
    try {
      if (modalType === 'approve') {
        await approveMutation.mutateAsync({ id: request.id, notes: actionNotes });
      } else if (modalType === 'reject') {
        await rejectMutation.mutateAsync({ id: request.id, notes: actionNotes });
      } else {
        await executeMutation.mutateAsync(request.id);
      }
      qc.invalidateQueries({ queryKey: ['write-offs'] });
      qc.invalidateQueries({ queryKey: ['write-off', id] });
      closeModal();
    } catch (err: unknown) {
      const e = err as { response?: { data?: { detail?: string } }; message?: string };
      setActionError(
        e?.response?.data?.detail ?? (err instanceof Error ? err.message : 'Action failed')
      );
    }
  };

  if (isLoading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  if (error || !request) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-gray-900 mb-2">Write-Off Not Found</h2>
          <p className="text-gray-600 mb-4">The write-off request does not exist.</p>
          <button
            onClick={() => navigate('/inventory/write-offs')}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors duration-200"
          >
            Back to Write-Offs
          </button>
        </div>
      </div>
    );
  }

  const sc = STATUS_CONFIG[request.status];

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center">
            <button
              onClick={() => navigate('/inventory/write-offs')}
              className="mr-4 p-2 text-gray-600 hover:text-gray-800 transition-colors duration-200"
              aria-label="Back to write-offs"
            >
              <ArrowLeft className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold text-gray-900 flex items-center gap-2">
                <Trash2 className="text-red-500" size={22} />
                {request.request_number}
              </h1>
              <p className="text-gray-600">Inventory write-off request</p>
            </div>
            <span
              className={`ml-4 inline-flex items-center gap-1 px-3 py-1 rounded-full text-xs font-medium ${sc.cls}`}
            >
              <sc.Icon size={12} />
              {sc.label}
            </span>
          </div>
          <div className="flex gap-2">
            {request.status === 'pending' && canApprove && (
              <>
                <button
                  onClick={() => openModal('approve')}
                  className="px-4 py-2 bg-green-600 text-white rounded-lg text-sm hover:bg-green-700 transition-colors"
                >
                  Approve
                </button>
                <button
                  onClick={() => openModal('reject')}
                  className="px-4 py-2 bg-red-600 text-white rounded-lg text-sm hover:bg-red-700 transition-colors"
                >
                  Reject
                </button>
              </>
            )}
            {request.status === 'approved' && canExecute && (
              <button
                onClick={() => openModal('execute')}
                className="px-4 py-2 bg-indigo-600 text-white rounded-lg text-sm hover:bg-indigo-700 transition-colors"
              >
                Execute
              </button>
            )}
          </div>
        </div>

        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6">
          <h3 className="text-lg font-semibold text-gray-900 mb-4">Request Details</h3>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <Field label="Request number">{request.request_number}</Field>
            <Field label="Status">{sc.label}</Field>
            <Field label="Item">
              <EntityLink type="inventoryItem" id={request.item} label={request.item_name} />
              <div className="text-xs text-gray-400">{request.item_sku}</div>
            </Field>
            <Field label="Location">
              <EntityLink
                type="stockLocation"
                id={request.location}
                label={request.location_name}
              />
            </Field>
            <Field label="Quantity">{request.quantity}</Field>
            <Field label="Unit cost">{formatCurrency(Number(request.unit_cost))}</Field>
            <Field label="Estimated cost">{formatCurrency(Number(request.estimated_cost))}</Field>
            <Field label="Created">{formatDateTime(request.created_at)}</Field>
            <div className="md:col-span-2">
              <Field label="Reason">{request.reason}</Field>
            </div>
            <div className="md:col-span-2">
              <Field label="Notes">{request.notes}</Field>
            </div>
          </dl>
        </div>

        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
          <h3 className="text-lg font-semibold text-gray-900 mb-4">Approval</h3>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <Field label="Requested by">
              <EntityLink type="user" id={request.requested_by} label={request.requested_by_name} />
            </Field>
            <Field label="Approved by">
              {request.approved_by ? (
                <EntityLink
                  type="user"
                  id={request.approved_by}
                  label={request.approved_by_name ?? `User #${request.approved_by}`}
                />
              ) : null}
            </Field>
            <Field label="Approved at">{formatDateTime(request.approved_at)}</Field>
            <Field label="Stock movement">
              {request.stock_movement ? `#${request.stock_movement}` : null}
            </Field>
            <div className="md:col-span-2">
              <Field label="Approval notes">{request.approval_notes}</Field>
            </div>
          </dl>
        </div>
      </div>

      {modalType && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
          <div className="bg-white rounded-xl shadow-xl p-6 max-w-sm w-full mx-4">
            <h2 className="text-base font-semibold text-gray-900 capitalize mb-4">
              {modalType} Write-Off
            </h2>
            <p className="text-sm text-gray-600 mb-4">
              {modalType === 'execute'
                ? `Execute write-off for ${request.quantity} × ${request.item_name}? Stock will be permanently deducted.`
                : `${modalType === 'approve' ? 'Approve' : 'Reject'} request ${request.request_number} for ${request.item_name}?`}
            </p>
            {modalType !== 'execute' && (
              <div className="mb-4">
                <label className="block text-xs font-medium text-gray-700 mb-1">
                  Notes {modalType === 'reject' && <span className="text-red-500">*</span>}
                </label>
                <textarea
                  rows={3}
                  title="Approval/rejection notes"
                  value={actionNotes}
                  onChange={e => setActionNotes(e.target.value)}
                  placeholder={
                    modalType === 'approve' ? 'Optional notes…' : 'Reason for rejection…'
                  }
                  className="w-full px-3 py-2 border border-gray-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 resize-none"
                />
              </div>
            )}
            {actionError && (
              <div className="flex items-center gap-2 bg-red-50 border border-red-200 rounded-lg px-3 py-2 text-xs text-red-700 mb-4">
                <AlertTriangle size={13} className="flex-shrink-0" />
                {actionError}
              </div>
            )}
            <div className="flex justify-end gap-3">
              <button
                onClick={closeModal}
                className="px-4 py-2 border border-gray-200 text-gray-600 rounded-lg text-sm hover:bg-gray-50 transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleAction}
                disabled={isPending || (modalType === 'reject' && !actionNotes.trim())}
                className={`px-4 py-2 text-white rounded-lg text-sm disabled:opacity-60 disabled:cursor-not-allowed transition-colors ${
                  modalType === 'reject'
                    ? 'bg-red-600 hover:bg-red-700'
                    : 'bg-green-600 hover:bg-green-700'
                }`}
              >
                {isPending
                  ? 'Processing…'
                  : modalType === 'approve'
                    ? 'Approve'
                    : modalType === 'reject'
                      ? 'Reject'
                      : 'Execute'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default WriteOffDetailPage;
