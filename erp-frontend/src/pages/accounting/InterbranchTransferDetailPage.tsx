// Inter-branch transfer detail page - read-only (reversal stays on the list page).
import React from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { interbranchService } from '../../services/interbranchService';
import { EntityLink, TransactionLink } from '../../components/entities';
import type { InterBranchTransfer } from '../../types/interbranch';

const formatCurrency = (value: string | number) =>
  new Intl.NumberFormat('en-NG', { style: 'currency', currency: 'NGN' }).format(
    typeof value === 'string' ? parseFloat(value) : value
  );

const formatDate = (iso: string): string =>
  new Date(iso).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });

const formatDateTime = (v: string | null | undefined) => (v ? new Date(v).toLocaleString() : '—');

const STATUS_BADGE: Record<InterBranchTransfer['status'], string> = {
  posted: 'bg-green-100 text-green-700',
  reversed: 'bg-gray-100 text-gray-600',
};

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <dt className="text-gray-500">{label}</dt>
    <dd className="text-gray-900">{children}</dd>
  </div>
);

const InterbranchTransferDetailPage: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();

  const {
    data: t,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['interbranch-transfer', id],
    queryFn: () => interbranchService.getTransfer(Number(id)),
    enabled: Boolean(id),
  });

  if (isLoading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  if (error || !t) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-gray-900 mb-2">Transfer Not Found</h2>
          <p className="text-gray-600 mb-4">The inter-branch transfer does not exist.</p>
          <button
            onClick={() => navigate('/accounting/interbranch-transfers')}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700"
          >
            Back to Inter-Branch Transfers
          </button>
        </div>
      </div>
    );
  }

  const card = 'bg-white rounded-lg shadow-sm border border-gray-200 p-6';

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center">
            <button
              onClick={() => navigate('/accounting/interbranch-transfers')}
              className="mr-4 p-2 text-gray-600 hover:text-gray-800"
              aria-label="Back to inter-branch transfers"
            >
              <ArrowLeft className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold text-gray-900">{t.transfer_number}</h1>
              <p className="text-gray-600">Inter-branch transfer</p>
            </div>
          </div>
          <span
            className={`px-3 py-1 rounded-full text-xs font-medium ${STATUS_BADGE[t.status] ?? 'bg-gray-100 text-gray-700'}`}
          >
            {t.status_display || t.status}
          </span>
        </div>

        <div className={`${card} mb-6`}>
          <h3 className="text-lg font-semibold text-gray-900 mb-4">Transfer</h3>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <Field label="Transfer number">{t.transfer_number}</Field>
            <Field label="Date">{formatDate(t.date)}</Field>
            <Field label="Amount">
              <span className="font-semibold">{formatCurrency(t.amount)}</span>
            </Field>
            <Field label="Status">{t.status_display || t.status}</Field>
            <Field label="Initiated by">
              {t.initiated_by ? (
                <EntityLink
                  type="user"
                  id={t.initiated_by}
                  label={t.initiated_by_name || `User #${t.initiated_by}`}
                />
              ) : (
                '—'
              )}
            </Field>
            <Field label="Created">{formatDateTime(t.created_at)}</Field>
            <div className="md:col-span-2">
              <Field label="Description">{t.description || '—'}</Field>
            </div>
          </dl>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 mb-6">
          <div className={card}>
            <h3 className="text-lg font-semibold text-gray-900 mb-4">From branch leg</h3>
            <dl className="space-y-3 text-sm">
              <Field label="Branch">
                <EntityLink type="branch" id={t.from_branch} label={t.from_branch_name} />
              </Field>
              <Field label="Account">
                <EntityLink type="glAccount" id={t.from_account} label={t.from_account_name} />
              </Field>
              <Field label="Transaction">
                <TransactionLink
                  id={t.source_transaction}
                  label={t.source_transaction_reference || `#${t.source_transaction}`}
                />
              </Field>
            </dl>
          </div>
          <div className={card}>
            <h3 className="text-lg font-semibold text-gray-900 mb-4">To branch leg</h3>
            <dl className="space-y-3 text-sm">
              <Field label="Branch">
                <EntityLink type="branch" id={t.to_branch} label={t.to_branch_name} />
              </Field>
              <Field label="Account">
                <EntityLink type="glAccount" id={t.to_account} label={t.to_account_name} />
              </Field>
              <Field label="Transaction">
                <TransactionLink
                  id={t.destination_transaction}
                  label={t.destination_transaction_reference || `#${t.destination_transaction}`}
                />
              </Field>
            </dl>
          </div>
        </div>

        {t.status === 'reversed' && (
          <div className={card}>
            <h3 className="text-lg font-semibold text-gray-900 mb-4">Reversal</h3>
            <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
              <Field label="Reversed by">
                {t.reversed_by ? (
                  <EntityLink type="user" id={t.reversed_by} label={`User #${t.reversed_by}`} />
                ) : (
                  '—'
                )}
              </Field>
              <Field label="Reversed at">{formatDateTime(t.reversed_at)}</Field>
              <div className="md:col-span-2">
                <Field label="Reason">{t.reversal_reason || '—'}</Field>
              </div>
            </dl>
          </div>
        )}
      </div>
    </div>
  );
};

export default InterbranchTransferDetailPage;
