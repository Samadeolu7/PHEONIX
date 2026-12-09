// Cashier account (till) detail page - read-only. No cash movements, reassignment or
// reversals from here (cash custody rules apply on the dedicated screens).
import React, { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, BookOpen } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { cashierAccountService } from '../../services/treasuryService';
import { journalVoucherService } from '../../services/journalVoucherService';
import { EntityLink, TransactionLink } from '../../components/entities';
import { naira, formatDay, todayIso } from './treasuryFormat';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';

const formatDateTime = (v: string | null | undefined) => (v ? new Date(v).toLocaleString() : '—');

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <dt className="text-gray-500">{label}</dt>
    <dd className="text-gray-900">{children}</dd>
  </div>
);

const Badge: React.FC<{ className: string; children: React.ReactNode }> = ({
  className,
  children,
}) => <span className={`px-3 py-1 rounded-full text-xs font-medium ${className}`}>{children}</span>;

const isScalar = (v: unknown): v is string | number | boolean =>
  typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean';

const labelOf = (k: string) => k.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());

const CashierAccountDetailPage: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const [summaryDate, setSummaryDate] = useState(todayIso());
  const { resolvePageAccess } = usePermission();

  const {
    data: till,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['cashier-account', id],
    queryFn: () => cashierAccountService.getById(Number(id)),
    enabled: Boolean(id),
  });

  const { data: summary, isLoading: summaryLoading } = useQuery({
    queryKey: ['cashier-account-summary', id, summaryDate],
    queryFn: () => cashierAccountService.getSummary(Number(id), summaryDate),
    enabled: Boolean(id) && Boolean(summaryDate),
  });

  // Postings are GL data: only load/show them when the user may view the ledger page.
  const ledgerMatch = matchRoutePage(`/accounts/${till?.account ?? 0}/ledger`);
  const canSeePostings =
    !ledgerMatch || resolvePageAccess(ledgerMatch.module, ledgerMatch.page, 'view') !== 'deny';

  const { data: postings, isLoading: postingsLoading } = useQuery({
    queryKey: ['cashier-account-postings', till?.account],
    queryFn: () =>
      journalVoucherService.getJournalVouchers({
        account: till!.account,
        page_size: 20,
        ordering: '-date',
      }),
    enabled: Boolean(till?.account) && canSeePostings,
  });

  if (isLoading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  if (error || !till) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-gray-900 mb-2">Cashier Account Not Found</h2>
          <p className="text-gray-600 mb-4">
            The cashier account you are looking for does not exist.
          </p>
          <button
            onClick={() => navigate('/treasury/cashier-accounts')}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700"
          >
            Back to Cashier Accounts
          </button>
        </div>
      </div>
    );
  }

  const summaryObj = (summary ?? {}) as Record<string, unknown>;
  const scalarRows = Object.entries(summaryObj).filter(([, v]) => isScalar(v));
  const groups = Object.entries(summaryObj).filter(
    ([, v]) => v && typeof v === 'object' && !Array.isArray(v)
  ) as [string, Record<string, unknown>][];

  const card = 'bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6';
  const h3 = 'text-lg font-semibold text-gray-900 mb-4';

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center">
            <button
              onClick={() => navigate('/treasury/cashier-accounts')}
              className="mr-4 p-2 text-gray-600 hover:text-gray-800"
              aria-label="Back to cashier accounts"
            >
              <ArrowLeft className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold text-gray-900">{till.name}</h1>
              <p className="text-gray-600 font-mono text-sm">{till.account_number}</p>
            </div>
          </div>
          <div className="flex items-center space-x-3">
            {!till.is_active ? (
              <Badge className="bg-gray-100 text-gray-700">Inactive</Badge>
            ) : (
              <Badge className="bg-green-100 text-green-800">Active</Badge>
            )}
            {till.is_suspended && <Badge className="bg-red-100 text-red-800">Suspended</Badge>}
          </div>
        </div>

        <div className={card}>
          <h3 className={h3}>Till details</h3>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <Field label="Account number">{till.account_number}</Field>
            <Field label="Name">{till.name}</Field>
            <Field label="Cashier">
              <EntityLink
                type="user"
                id={till.cashier}
                label={till.cashier_name ?? `User #${till.cashier}`}
              />
            </Field>
            <Field label="Branch">
              {till.branch ? (
                <EntityLink
                  type="branch"
                  id={till.branch}
                  label={till.branch_name ?? `Branch #${till.branch}`}
                />
              ) : (
                '—'
              )}
            </Field>
            <Field label="GL account">
              <EntityLink
                type="glAccount"
                id={till.account}
                label={
                  [till.account_code, till.account_name].filter(Boolean).join(' - ') ||
                  `Account #${till.account}`
                }
              />
            </Field>
            <Field label="Parent account">
              {[till.parent_account_code, till.parent_account_name].filter(Boolean).join(' - ') ||
                '—'}
            </Field>
            <Field label="Current balance">
              <span className="font-semibold">{naira(till.current_balance)}</span>
            </Field>
            <Field label="Daily collection limit">
              {till.daily_collection_limit ? naira(till.daily_collection_limit) : 'No limit'}
            </Field>
            <Field label="Requires dual approval">
              {till.requires_dual_approval ? 'Yes' : 'No'}
            </Field>
            <Field label="Needs reconciliation">
              {till.needs_reconciliation === undefined
                ? '—'
                : till.needs_reconciliation
                  ? 'Yes'
                  : 'No'}
            </Field>
            <Field label="Last reconciled">
              {formatDateTime(till.last_reconciled_at)}
              {till.last_reconciled_by ? (
                <>
                  {' by '}
                  <EntityLink
                    type="user"
                    id={till.last_reconciled_by}
                    label={`User #${till.last_reconciled_by}`}
                  />
                </>
              ) : null}
            </Field>
            <Field label="Created">{formatDateTime(till.created_at)}</Field>
            <Field label="Updated">{formatDateTime(till.updated_at)}</Field>
          </dl>
          <div className="mt-4">
            <EntityLink
              type="glAccount"
              id={till.account}
              label={
                <span className="inline-flex items-center text-blue-600 hover:underline">
                  <BookOpen className="h-4 w-4 mr-1" />
                  View ledger
                </span>
              }
            />
          </div>
        </div>

        <div className={card}>
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-lg font-semibold text-gray-900">Daily summary</h3>
            <input
              type="date"
              value={summaryDate}
              max={todayIso()}
              onChange={e => e.target.value && setSummaryDate(e.target.value)}
              className="border border-gray-300 rounded-lg px-3 py-1.5 text-sm"
              aria-label="Summary date"
            />
          </div>
          {summaryLoading ? (
            <p className="text-sm text-gray-500">Loading summary...</p>
          ) : !summary ? (
            <p className="text-sm text-gray-500">No summary available for this date.</p>
          ) : (
            <>
              <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
                {scalarRows.map(([k, v]) => (
                  <Field key={k} label={labelOf(k)}>
                    {typeof v === 'boolean'
                      ? v
                        ? 'Yes'
                        : 'No'
                      : /amount|balance|limit|remaining/i.test(k) && !isNaN(Number(v))
                        ? naira(v as string | number)
                        : String(v)}
                  </Field>
                ))}
              </dl>
              {groups.map(([gk, g]) => (
                <div key={gk} className="mt-4">
                  <h4 className="text-sm font-semibold text-gray-700 mb-2">{labelOf(gk)}</h4>
                  <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
                    {Object.entries(g)
                      .filter(([, v]) => isScalar(v))
                      .map(([k, v]) => (
                        <Field key={k} label={labelOf(k)}>
                          {typeof v === 'boolean'
                            ? v
                              ? 'Yes'
                              : 'No'
                            : /amount/i.test(k) && !isNaN(Number(v))
                              ? naira(v as string | number)
                              : String(v)}
                        </Field>
                      ))}
                  </dl>
                </div>
              ))}
            </>
          )}
        </div>

        {canSeePostings && (
          <div className={card}>
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-lg font-semibold text-gray-900">Recent GL postings</h3>
              <EntityLink
                type="glAccount"
                id={till.account}
                label={<span className="text-sm text-blue-600 hover:underline">View all</span>}
              />
            </div>
            {postingsLoading ? (
              <p className="text-sm text-gray-500">Loading postings...</p>
            ) : !postings || postings.results.length === 0 ? (
              <p className="text-sm text-gray-500">No postings found.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-gray-500 border-b">
                      <th className="py-2 pr-4">Date</th>
                      <th className="py-2 pr-4">Reference</th>
                      <th className="py-2">Description</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {postings.results.map(t => (
                      <tr key={t.id}>
                        <td className="py-2 pr-4 text-gray-600">{formatDay(t.date)}</td>
                        <td className="py-2 pr-4">
                          <TransactionLink id={t.id} label={t.reference_number || `#${t.id}`} />
                        </td>
                        <td className="py-2 text-gray-700">{t.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

export default CashierAccountDetailPage;
