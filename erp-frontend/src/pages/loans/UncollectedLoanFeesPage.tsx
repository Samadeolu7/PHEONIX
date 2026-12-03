/**
 * Loans with fees that should already have been charged but never were
 * (approval/disbursement fees skipped before they were posted together with
 * the approval/disbursement). Collect takes them from the client's savings.
 */
import React, { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { AlertTriangle, RefreshCw } from 'lucide-react';
import { loanService, UncollectedFee, UncollectedFeesRow } from '../../services/loanService';

function fmt(n: string | number): string {
  return Number(n || 0).toLocaleString('en-NG', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function apiError(e: unknown, fallback: string): string {
  const data = (e as any)?.response?.data ?? (e as any)?.details;
  if (data && typeof data.detail === 'string') return data.detail;
  const msg = (e as any)?.message;
  return typeof msg === 'string' && msg ? msg : fallback;
}

const TRIGGER_LABEL: Record<UncollectedFee['posting_trigger'], string> = {
  registration: 'registration',
  approval: 'approval',
  disbursement: 'disbursement',
};

export default function UncollectedLoanFeesPage() {
  const { data: rows = [], isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['loans', 'uncollected-fees'],
    queryFn: () => loanService.listUncollectedFees(),
  });
  const [busy, setBusy] = useState<number | null>(null);
  const [bulk, setBulk] = useState<{ done: number; total: number } | null>(null);
  const [errors, setErrors] = useState<Record<number, string>>({});
  const [search, setSearch] = useState('');

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((r) => `${r.loan_number} ${r.client_name} ${r.branch_name}`.toLowerCase().includes(q));
  }, [rows, search]);

  const grandTotal = filtered.reduce((sum, r) => sum + Number(r.total), 0);

  /** Post every trigger's fees for one loan. Returns an error message, or '' on success. */
  async function collectRow(row: UncollectedFeesRow): Promise<string> {
    const triggers = Array.from(new Set(row.fees.map((f) => f.posting_trigger)));
    try {
      for (const t of triggers) {
        await loanService.collectLoanFees(row.id, t);
      }
      return '';
    } catch (e) {
      return apiError(e, 'Could not collect the fees.');
    }
  }

  async function collect(row: UncollectedFeesRow) {
    if (!window.confirm(`Collect ₦${fmt(row.total)} in fees for ${row.loan_number} (${row.client_name}) from savings?`)) return;
    setBusy(row.id);
    setErrors((prev) => ({ ...prev, [row.id]: '' }));
    const err = await collectRow(row);
    setErrors((prev) => ({ ...prev, [row.id]: err }));
    if (!err) toast.success(`Fees collected for ${row.loan_number}.`);
    setBusy(null);
    refetch();
  }

  // Loans one at a time, so one client's short savings doesn't stop the rest.
  async function collectAll() {
    const list = filtered;
    if (list.length === 0) return;
    if (!window.confirm(
      `Collect ₦${fmt(grandTotal)} in fees for ${list.length} loan${list.length === 1 ? '' : 's'} from the clients' savings?\n\n` +
      'Loans whose savings can\'t cover their fees are skipped and marked with the reason.'
    )) return;
    setBulk({ done: 0, total: list.length });
    let ok = 0;
    const failed: Record<number, string> = {};
    for (const [i, row] of list.entries()) {
      setBusy(row.id);
      const err = await collectRow(row);
      if (err) failed[row.id] = err; else ok += 1;
      setBulk({ done: i + 1, total: list.length });
    }
    setBusy(null);
    setBulk(null);
    setErrors(failed);
    const nFailed = Object.keys(failed).length;
    if (nFailed === 0) toast.success(`Fees collected for all ${ok} loan${ok === 1 ? '' : 's'}.`);
    else toast.warning(`Collected for ${ok} loan${ok === 1 ? '' : 's'}; ${nFailed} could not be collected — see the reasons in the list.`, { duration: 15000 });
    refetch();
  }

  return (
    <div className="mx-auto max-w-7xl space-y-4 p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-gray-900">Uncollected Loan Fees</h1>
          <p className="text-sm text-gray-500">
            Loans whose approval or disbursement fees were never charged. Collecting takes them from the client's savings.
          </p>
        </div>
        <button
          type="button"
          onClick={() => refetch()}
          className="flex items-center gap-2 rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm hover:bg-gray-50"
        >
          <RefreshCw className={`h-4 w-4 ${isFetching ? 'animate-spin' : ''}`} /> Refresh
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search loan, client or branch…"
          className="w-full max-w-sm rounded-lg border border-gray-200 px-3 py-2 text-sm"
        />
        <span className="text-sm text-gray-600">
          {filtered.length} loan{filtered.length === 1 ? '' : 's'} · ₦{fmt(grandTotal)} uncollected
        </span>
        {filtered.length > 0 && (
          <button
            type="button"
            onClick={collectAll}
            disabled={busy !== null || bulk !== null}
            className="ml-auto rounded-lg bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-50"
          >
            {bulk
              ? `Collecting… ${bulk.done}/${bulk.total}`
              : `Collect all ${filtered.length === rows.length ? '' : 'shown '}(${filtered.length}) from savings`}
          </button>
        )}
      </div>

      {isLoading && <p className="text-sm text-gray-500">Loading…</p>}
      {error && <p className="text-sm text-red-600">{apiError(error, 'Could not load the list.')}</p>}
      {!isLoading && !error && filtered.length === 0 && (
        <p className="rounded-xl bg-white p-6 text-center text-sm text-gray-500 shadow-sm">No loans with uncollected fees.</p>
      )}

      {filtered.length > 0 && (
        <div className="overflow-x-auto rounded-xl bg-white shadow-sm">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-3">Loan</th>
                <th className="px-4 py-3">Client</th>
                <th className="px-4 py-3">Branch</th>
                <th className="px-4 py-3">Fees not collected</th>
                <th className="px-4 py-3 text-right">Total</th>
                <th className="px-4 py-3 text-right">Savings available</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {filtered.map((r) => {
                const short = Number(r.savings_available) < Number(r.total);
                return (
                  <tr key={r.id} className="align-top">
                    <td className="px-4 py-3">
                      <Link to={`/loans/accounts/${r.id}`} className="font-medium text-blue-600 hover:underline">
                        {r.loan_number}
                      </Link>
                      <div className="text-xs text-gray-500">{r.product_name} · {r.status}</div>
                    </td>
                    <td className="px-4 py-3">{r.client_name}</td>
                    <td className="px-4 py-3">{r.branch_name}</td>
                    <td className="px-4 py-3">
                      {r.fees.map((f) => (
                        <div key={f.id}>
                          {f.name} — ₦{fmt(f.amount)}{' '}
                          <span className="text-xs text-gray-500">(at {TRIGGER_LABEL[f.posting_trigger]})</span>
                        </div>
                      ))}
                    </td>
                    <td className="px-4 py-3 text-right font-medium">₦{fmt(r.total)}</td>
                    <td className={`px-4 py-3 text-right ${short ? 'text-red-600' : 'text-gray-900'}`}>
                      ₦{fmt(r.savings_available)}
                      {short && (
                        <div className="flex items-center justify-end gap-1 text-xs">
                          <AlertTriangle className="h-3 w-3" /> not enough
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={() => collect(r)}
                        disabled={busy !== null || bulk !== null}
                        className="whitespace-nowrap rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                      >
                        {busy === r.id ? 'Collecting…' : 'Collect from savings'}
                      </button>
                      {errors[r.id] && <p className="mt-1 max-w-xs text-left text-xs text-red-600">{errors[r.id]}</p>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
