/**
 * Open loans whose client holds less savings than their loan product
 * requires, and loan products with no savings requirement set.
 */
import React, { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { loanService } from '../../services/loanService';
import { ClientLink, LoanLink } from '../../components/entities';

function fmt(n: string | number): string {
  return Number(n || 0).toLocaleString('en-NG', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function LoanSavingsShortfallsPage() {
  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['loans', 'savings-shortfalls'],
    queryFn: () => loanService.getSavingsShortfalls(),
  });
  const [search, setSearch] = useState('');

  const loans = useMemo(() => {
    const rows = data?.loans ?? [];
    const q = search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((r) => `${r.loan_number} ${r.client_name} ${r.branch_name} ${r.product_name}`.toLowerCase().includes(q));
  }, [data, search]);
  const totalShort = loans.reduce((sum, r) => sum + Number(r.shortfall), 0);
  const products = data?.products_without_requirement ?? [];

  return (
    <div className="mx-auto max-w-7xl space-y-4 p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-gray-900">Loan Savings Shortfalls</h1>
          <p className="text-sm text-gray-500">
            Open loans whose client holds less savings than their loan product requires. Savings is only
            required where the product sets a savings requirement.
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

      {products.length > 0 && (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
          <p className="font-semibold">Loan products with no savings requirement set (no savings required)</p>
          <ul className="mt-1 list-disc pl-5">
            {products.map((p) => (
              <li key={p.id}>
                <Link to={`/loans/products/${p.id}/config`} className="hover:underline">{p.name}</Link>
                {p.branch_name ? ` — ${p.branch_name}` : ''}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search loan, client, branch or product…"
          className="w-full max-w-sm rounded-lg border border-gray-200 px-3 py-2 text-sm"
        />
        <span className="text-sm text-gray-600">
          {loans.length} loan{loans.length === 1 ? '' : 's'} · ₦{fmt(totalShort)} short in total
        </span>
      </div>

      {isLoading && <p className="text-sm text-gray-500">Loading…</p>}
      {error && <p className="text-sm text-red-600">Could not load the report.</p>}
      {!isLoading && !error && loans.length === 0 && (
        <p className="rounded-xl bg-white p-6 text-center text-sm text-gray-500 shadow-sm">Every open loan has the savings it requires.</p>
      )}

      {loans.length > 0 && (
        <div className="overflow-x-auto rounded-xl bg-white shadow-sm">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-3">Loan</th>
                <th className="px-4 py-3">Client</th>
                <th className="px-4 py-3">Branch</th>
                <th className="px-4 py-3">Rule</th>
                <th className="px-4 py-3 text-right">Loan amount</th>
                <th className="px-4 py-3 text-right">Required</th>
                <th className="px-4 py-3 text-right">Savings</th>
                <th className="px-4 py-3 text-right">Short by</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {loans.map((r) => (
                <tr key={`${r.id}-${r.requirement}`}>
                  <td className="px-4 py-3">
                    <LoanLink className="font-medium text-blue-600" id={r.id} number={r.loan_number} />
                    <div className="text-xs text-gray-500">{r.product_name} · {r.status}</div>
                  </td>
                  <td className="px-4 py-3"><ClientLink id={r.client_id} name={r.client_name} /></td>
                  <td className="px-4 py-3">{r.branch_name}</td>
                  <td className="px-4 py-3 text-xs text-gray-600">{r.requirement}</td>
                  <td className="px-4 py-3 text-right">₦{fmt(r.loan_amount)}</td>
                  <td className="px-4 py-3 text-right">₦{fmt(r.required)}</td>
                  <td className="px-4 py-3 text-right">₦{fmt(r.savings_balance)}</td>
                  <td className="px-4 py-3 text-right font-medium text-red-600">₦{fmt(r.shortfall)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
