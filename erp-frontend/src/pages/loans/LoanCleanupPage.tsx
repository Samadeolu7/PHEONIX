/**
 * Loan clean-up: fixes for loans left in a wrong state by older bugs, for
 * staff without server access (same rules as the close_paid_off_loans and
 * refund_rejected_loan_fees commands).
 *
 *  - Paid off but still open: the client paid the whole balance but the loan
 *    was never closed, and late penalties kept being charged. Closing reverses
 *    the penalties charged after payoff and marks the loan Fully Paid.
 *  - Rejected loans holding fees: fees taken for a loan that was rejected or
 *    cancelled before payout. Refunding puts the refundable ones back in the
 *    client's savings.
 */
import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { RefreshCw } from 'lucide-react';
import { loanService, PaidOffOpenLoan, RejectedFeeRefund } from '../../services/loanService';
import { ClientLink, LoanLink } from '../../components/entities';

function fmt(n: string | number): string {
  return Number(n || 0).toLocaleString('en-NG', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function apiError(e: unknown, fallback: string): string {
  const data = (e as any)?.response?.data ?? (e as any)?.details;
  if (data && typeof data.detail === 'string') return data.detail;
  const msg = (e as any)?.message;
  return typeof msg === 'string' && msg ? msg : fallback;
}

type Tab = 'paid-off' | 'fee-refunds';

export default function LoanCleanupPage() {
  const [tab, setTab] = useState<Tab>('paid-off');
  return (
    <div className="mx-auto max-w-7xl space-y-4 p-4 sm:p-6">
      <div>
        <h1 className="text-xl font-semibold text-gray-900">Loan Clean-up</h1>
        <p className="text-sm text-gray-500">
          Loans left in the wrong state by issues that are now fixed. Check each one, then fix it with its button.
        </p>
      </div>
      <div className="flex gap-2 border-b border-gray-200">
        {([['paid-off', 'Paid off but still open'], ['fee-refunds', 'Rejected loans holding fees']] as [Tab, string][]).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium ${
              tab === key ? 'border-gray-900 text-gray-900' : 'border-transparent text-gray-500 hover:text-gray-700'
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === 'paid-off' ? <PaidOffOpen /> : <FeeRefunds />}
    </div>
  );
}

function Toolbar({ text, onRefresh, fetching }: { text: string; onRefresh: () => void; fetching: boolean }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <p className="text-sm text-gray-600">{text}</p>
      <button
        type="button"
        onClick={onRefresh}
        className="flex items-center gap-2 rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm hover:bg-gray-50"
      >
        <RefreshCw className={`h-4 w-4 ${fetching ? 'animate-spin' : ''}`} /> Refresh
      </button>
    </div>
  );
}

function PaidOffOpen() {
  const { data: rows = [], isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['loans', 'cleanup', 'paid-off-open'],
    queryFn: () => loanService.listPaidOffOpenLoans(),
  });
  const [busy, setBusy] = useState<number | null>(null);
  const [closingAll, setClosingAll] = useState(false);
  const [errors, setErrors] = useState<Record<number, string>>({});
  const ready = rows.filter((r) => r.eligible);

  async function closeAll() {
    const penalties = ready.reduce((sum, r) => sum + Number(r.late_penalty_total), 0);
    if (!window.confirm(
      `Close all ${ready.length} loan${ready.length === 1 ? '' : 's'} with a green button as Fully Paid?`
      + (penalties > 0 ? `\n\nPenalties charged after payoff (₦${fmt(penalties)} in total) will be reversed.` : '')
      + '\n\nAny kobo left on a loan goes to Rounding Differences (5390).',
    )) return;
    setClosingAll(true);
    try {
      const res = await loanService.closeAllPaidOffLoans();
      const skipped = res.skipped.filter((s) => ready.some((r) => r.loan_number === s.loan_number));
      if (skipped.length) {
        toast.warning(
          `Closed ${res.closed.length}. Not closed: ${skipped.map((s) => `${s.loan_number} (${s.reason})`).join('; ')}`,
          { duration: 20000 },
        );
      } else {
        toast.success(`Closed ${res.closed.length} loan${res.closed.length === 1 ? '' : 's'} as Fully Paid.`);
      }
    } catch (e) {
      toast.error(apiError(e, 'Could not close the loans.'));
    } finally {
      setClosingAll(false);
      refetch();
    }
  }

  async function close(row: PaidOffOpenLoan) {
    const penalties = Number(row.late_penalty_total) > 0
      ? `\n\n${row.late_penalty_count} penalty charge(s) totalling ₦${fmt(row.late_penalty_total)} made after the payoff will be reversed.`
      : '';
    const kobo = Number(row.kobo_residue) !== 0
      ? `\n\n₦${fmt(row.kobo_residue)} left on the loan goes to Rounding Differences (5390).`
      : '';
    if (!window.confirm(
      `Close ${row.loan_number} (${row.client_name}) as Fully Paid on ${row.paid_off_on}?${penalties}${kobo}`,
    )) return;
    setBusy(row.id);
    setErrors((p) => ({ ...p, [row.id]: '' }));
    try {
      await loanService.closePaidOffLoan(row.id);
      toast.success(`${row.loan_number} closed as Fully Paid.`);
      refetch();
    } catch (e) {
      setErrors((p) => ({ ...p, [row.id]: apiError(e, 'Could not close this loan.') }));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-3">
      <Toolbar
        text="The client paid the whole balance but the loan stayed open (and may have kept getting late penalties). Closing reverses any penalty charged after the payoff, clears any kobo left on the loan to Rounding Differences (5390), and marks the loan Fully Paid. The client's statement won't show the reversed penalties."
        onRefresh={() => refetch()}
        fetching={isFetching}
      />
      {ready.length > 0 && (
        <div className="flex justify-end">
          <button
            type="button"
            onClick={closeAll}
            disabled={closingAll || busy !== null}
            className="rounded-lg bg-green-600 px-4 py-2 text-sm font-medium text-white hover:bg-green-700 disabled:opacity-50"
          >
            {closingAll ? 'Closing…' : `Close all ${ready.length} as Fully Paid`}
          </button>
        </div>
      )}
      {isLoading && <p className="text-sm text-gray-500">Loading…</p>}
      {error && <p className="text-sm text-red-600">{apiError(error, 'Could not load the list.')}</p>}
      {!isLoading && !error && rows.length === 0 && (
        <p className="rounded-xl bg-white p-6 text-center text-sm text-gray-500 shadow-sm">No paid-off loans left open.</p>
      )}
      {rows.length > 0 && (
        <div className="overflow-x-auto rounded-xl bg-white shadow-sm">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-3">Loan</th>
                <th className="px-4 py-3">Client</th>
                <th className="px-4 py-3">Branch</th>
                <th className="px-4 py-3">Paid off on</th>
                <th className="px-4 py-3 text-right">Penalties after payoff</th>
                <th className="px-4 py-3 text-right">Shows as owing now</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {rows.map((r) => {
                const showing = Number(r.outstanding_principal) + Number(r.outstanding_interest)
                  + Number(r.outstanding_fees) + Number(r.outstanding_penalties);
                return (
                  <tr key={r.id} className="align-top">
                    <td className="px-4 py-3">
                      <LoanLink className="font-medium text-blue-600" id={r.id} number={r.loan_number} />
                      <div className="text-xs text-gray-500">{r.product_name} · {r.status}</div>
                    </td>
                    <td className="px-4 py-3"><ClientLink id={r.client_id} name={r.client_name} /></td>
                    <td className="px-4 py-3">{r.branch_name}</td>
                    <td className="px-4 py-3">
                      {r.paid_off_on ?? '—'}
                      {r.legacy && <div className="text-xs text-gray-500">repaid before the system started</div>}
                    </td>
                    <td className="px-4 py-3 text-right">
                      ₦{fmt(r.late_penalty_total)}
                      {r.late_penalty_count > 0 && (
                        <div className="text-xs text-gray-500">{r.late_penalty_count} charge{r.late_penalty_count === 1 ? '' : 's'}</div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      ₦{fmt(showing)}
                      {Number(r.kobo_residue) !== 0 && (
                        <div className="text-xs text-gray-500">₦{fmt(r.kobo_residue)} to Rounding Differences</div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {r.eligible ? (
                        <button
                          type="button"
                          onClick={() => close(r)}
                          disabled={busy !== null || closingAll}
                          className="whitespace-nowrap rounded-lg bg-green-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-green-700 disabled:opacity-50"
                        >
                          {busy === r.id ? 'Closing…' : 'Close as Fully Paid'}
                        </button>
                      ) : (
                        <p className="max-w-xs text-left text-xs text-amber-700">Needs a manual check: {r.reason}</p>
                      )}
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

function FeeRefunds() {
  const { data: rows = [], isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['loans', 'cleanup', 'fee-refunds'],
    queryFn: () => loanService.listRejectedFeeRefunds(),
  });
  const [busy, setBusy] = useState<number | null>(null);
  const [errors, setErrors] = useState<Record<number, string>>({});

  async function refund(row: RejectedFeeRefund) {
    if (!window.confirm(
      `Refund ₦${fmt(row.refund_total)} in fees for ${row.loan_number} (${row.client_name}) back to their savings?`,
    )) return;
    setBusy(row.id);
    setErrors((p) => ({ ...p, [row.id]: '' }));
    try {
      await loanService.refundRejectedLoanFees(row.id);
      toast.success(`₦${fmt(row.refund_total)} refunded to ${row.client_name}'s savings.`);
      refetch();
    } catch (e) {
      setErrors((p) => ({ ...p, [row.id]: apiError(e, 'Could not refund these fees.') }));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-3">
      <Toolbar
        text="Fees taken for loans that were rejected or cancelled before being paid out. Refunding puts the refundable ones back in the client's savings. Fees marked non-refundable on the loan product are kept."
        onRefresh={() => refetch()}
        fetching={isFetching}
      />
      {isLoading && <p className="text-sm text-gray-500">Loading…</p>}
      {error && <p className="text-sm text-red-600">{apiError(error, 'Could not load the list.')}</p>}
      {!isLoading && !error && rows.length === 0 && (
        <p className="rounded-xl bg-white p-6 text-center text-sm text-gray-500 shadow-sm">No rejected loans holding refundable fees.</p>
      )}
      {rows.length > 0 && (
        <div className="overflow-x-auto rounded-xl bg-white shadow-sm">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-3">Loan</th>
                <th className="px-4 py-3">Client</th>
                <th className="px-4 py-3">Branch</th>
                <th className="px-4 py-3">Fees</th>
                <th className="px-4 py-3 text-right">To refund</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {rows.map((r) => (
                <tr key={r.id} className="align-top">
                  <td className="px-4 py-3">
                    <LoanLink className="font-medium text-blue-600" id={r.id} number={r.loan_number} />
                    <div className="text-xs text-gray-500">{r.product_name} · {r.status}</div>
                  </td>
                  <td className="px-4 py-3"><ClientLink id={r.client_id} name={r.client_name} /></td>
                  <td className="px-4 py-3">{r.branch_name}</td>
                  <td className="px-4 py-3 text-xs">
                    {r.refunds.map((f, i) => <div key={`r${i}`}>{f.description} — ₦{fmt(f.amount)}</div>)}
                    {r.kept.map((f, i) => (
                      <div key={`k${i}`} className="text-gray-500">{f.description} — ₦{fmt(f.amount)} (non-refundable, kept)</div>
                    ))}
                    {r.cash_fees.map((f, i) => (
                      <div key={`c${i}`} className="text-amber-700">
                        {f.description} — ₦{fmt(f.amount)} (paid in cash: refund at the till in the client's branch)
                      </div>
                    ))}
                  </td>
                  <td className="px-4 py-3 text-right font-medium">₦{fmt(r.refund_total)}</td>
                  <td className="px-4 py-3 text-right">
                    {Number(r.refund_total) > 0 && (
                      <button
                        type="button"
                        onClick={() => refund(r)}
                        disabled={busy !== null}
                        className="whitespace-nowrap rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                      >
                        {busy === r.id ? 'Refunding…' : 'Refund to savings'}
                      </button>
                    )}
                    {errors[r.id] && <p className="mt-1 max-w-xs text-left text-xs text-red-600">{errors[r.id]}</p>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
