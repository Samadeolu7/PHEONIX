// Expense Category Detail Page - read-only view of a category, its budget and recent expenses
import React from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, Edit } from 'lucide-react';
import { expenseCategoryService } from '../../services/expenseCategoryService';
import { expenseService } from '../../services/expenseService';
import { EntityLink } from '../../components/entities';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';

const formatCurrency = (amount: string | number | null | undefined) =>
  `₦${parseFloat(amount?.toString() || '0').toLocaleString('en-NG', { minimumFractionDigits: 2 })}`;

const formatDate = (d?: string | null) =>
  d
    ? new Date(d).toLocaleDateString('en-NG', { year: 'numeric', month: 'short', day: 'numeric' })
    : '—';

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <dt className="text-sm font-medium text-gray-500">{label}</dt>
    <dd className="mt-1 text-sm text-gray-900">{children || '—'}</dd>
  </div>
);

const ExpenseCategoryDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const categoryId = Number(id);
  const { hasPageAccess, resolvePageAccess } = usePermission();
  const editMatch = matchRoutePage(`/expenses/categories/${categoryId}/edit`);
  const canEdit = !editMatch || hasPageAccess(editMatch.module, editMatch.page, editMatch.action);
  const relatedMatch = matchRoutePage('/expenses');
  const canSeeRelated =
    !relatedMatch || resolvePageAccess(relatedMatch.module, relatedMatch.page, 'view') !== 'deny';

  const {
    data: category,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['expense-category', categoryId],
    queryFn: () => expenseCategoryService.getExpenseCategory(categoryId),
    enabled: Boolean(id),
  });

  const { data: budget } = useQuery({
    queryKey: ['expense-category-budget', categoryId],
    queryFn: () => expenseCategoryService.getBudgetStatus(categoryId),
    enabled: Boolean(id) && Boolean(category),
  });

  const { data: expenses, isLoading: expensesLoading } = useQuery({
    queryKey: ['expense-category-expenses', categoryId],
    queryFn: () => expenseService.getExpenses({ category: categoryId, page_size: 20 }),
    enabled: Boolean(id) && Boolean(category) && canSeeRelated,
  });

  const back = (
    <Link
      to="/expenses/categories"
      className="inline-flex items-center text-sm text-gray-600 hover:text-gray-900"
    >
      <ArrowLeft className="h-4 w-4 mr-1" /> Back to expense categories
    </Link>
  );

  if (isLoading) {
    return <div className="p-6 text-gray-500">Loading expense category...</div>;
  }

  if (error || !category) {
    return (
      <div className="p-6 space-y-4">
        {back}
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-red-700">
          {error ? 'Failed to load expense category.' : 'Expense category not found.'}
        </div>
      </div>
    );
  }

  return (
    <div className="p-6 space-y-6">
      {back}

      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">{category.name}</h1>
          <p className="text-sm text-gray-500">Code: {category.code}</p>
        </div>
        <div className="flex items-center gap-3">
          <span
            className={`px-3 py-1 rounded-full text-xs font-medium ${
              category.requires_approval
                ? 'bg-yellow-100 text-yellow-800'
                : 'bg-green-100 text-green-800'
            }`}
          >
            {category.requires_approval ? 'Approval required' : 'No approval needed'}
          </span>
          {canEdit && (
            <Link
              to={`/expenses/categories/${category.id}/edit`}
              className="inline-flex items-center px-4 py-2 rounded-lg bg-blue-600 text-white text-sm hover:bg-blue-700"
            >
              <Edit className="h-4 w-4 mr-2" /> Edit
            </Link>
          )}
        </div>
      </div>

      <div className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4">Details</h2>
        <dl className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <Field label="Description">{category.description}</Field>
          <Field label="Expense account">
            <EntityLink
              type="glAccount"
              id={category.expense_account}
              label={category.expense_account_name}
            />
          </Field>
          <Field label="Prepaid account">
            {category.prepaid_account ? (
              <EntityLink
                type="glAccount"
                id={category.prepaid_account}
                label={category.prepaid_account_name}
              />
            ) : null}
          </Field>
          <Field label="Product">{category.product ? `#${category.product}` : null}</Field>
          <Field label="Requires approval">{category.requires_approval ? 'Yes' : 'No'}</Field>
          <Field label="Approval threshold">
            {category.approval_threshold ? formatCurrency(category.approval_threshold) : null}
          </Field>
          <Field label="Budget amount">
            {category.budget_amount ? formatCurrency(category.budget_amount) : null}
          </Field>
          <Field label="Budget period">{category.budget_period}</Field>
          <Field label="Branch">
            {category.branch ? (
              <EntityLink type="branch" id={category.branch} label={`Branch #${category.branch}`} />
            ) : null}
          </Field>
          <Field label="Created">{formatDate(category.created_at)}</Field>
          <Field label="Updated">{formatDate(category.updated_at)}</Field>
        </dl>
      </div>

      <div className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4">Budget status</h2>
        {!budget ? (
          <p className="text-sm text-gray-500">Loading budget status...</p>
        ) : !budget.budget_amount ? (
          <p className="text-sm text-gray-500">{budget.message || 'No budget set.'}</p>
        ) : (
          <>
            <dl className="grid grid-cols-1 md:grid-cols-4 gap-4">
              <Field label="Budget">
                {formatCurrency(budget.budget_amount)}
                {budget.budget_period ? ` (${budget.budget_period})` : ''}
              </Field>
              <Field label="Period start">{formatDate(budget.period_start)}</Field>
              <Field label="Spent">{formatCurrency(budget.total_spent)}</Field>
              <Field label="Remaining">{formatCurrency(budget.remaining)}</Field>
            </dl>
            {budget.utilization_percent !== undefined && (
              <div className="mt-4">
                <div className="flex justify-between text-sm text-gray-600 mb-1">
                  <span>Utilization</span>
                  <span className={budget.is_over_budget ? 'text-red-600 font-medium' : ''}>
                    {budget.utilization_percent}%{budget.is_over_budget ? ' - over budget' : ''}
                  </span>
                </div>
                <div className="h-2 w-full rounded-full bg-gray-200">
                  <div
                    className={`h-2 rounded-full ${budget.is_over_budget ? 'bg-red-500' : 'bg-blue-500'}`}
                    style={{ width: `${Math.min(100, Math.max(0, budget.utilization_percent))}%` }}
                  />
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {canSeeRelated && (
        <div className="bg-white rounded-lg shadow p-6">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-lg font-semibold text-gray-900">Recent expenses</h2>
            <Link to="/expenses" className="text-sm text-blue-600 hover:underline">
              View all
            </Link>
          </div>
          {expensesLoading ? (
            <p className="text-sm text-gray-500">Loading expenses...</p>
          ) : !expenses?.results?.length ? (
            <p className="text-sm text-gray-500">No expenses in this category.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-gray-200 text-sm">
                <thead>
                  <tr className="text-left text-xs uppercase text-gray-500">
                    <th className="py-2 pr-4">Reference</th>
                    <th className="py-2 pr-4">Date</th>
                    <th className="py-2 pr-4">Payee</th>
                    <th className="py-2 pr-4">Status</th>
                    <th className="py-2 text-right">Amount</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {expenses.results.map(e => (
                    <tr key={e.id}>
                      <td className="py-2 pr-4">
                        <EntityLink type="expense" id={e.id} label={e.reference_number} />
                      </td>
                      <td className="py-2 pr-4">{formatDate(e.expense_date)}</td>
                      <td className="py-2 pr-4">{e.payee_name || '—'}</td>
                      <td className="py-2 pr-4 capitalize">{e.status}</td>
                      <td className="py-2 text-right">{formatCurrency(e.total_amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default ExpenseCategoryDetailPage;
