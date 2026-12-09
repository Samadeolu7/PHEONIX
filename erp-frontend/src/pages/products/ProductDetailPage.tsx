// Product Detail Page - read-only summary of a loan or savings product
import React from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Settings2, Users } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { api as apiClient } from '../../api';
import { loanService } from '../../services/loanService';
import type { LoanProduct, LoanProductFee } from '../../services/loanService';
import { getSavingsProductConfig } from '../../services/savingsService';
import type { SavingsProductConfig } from '../../services/savingsService';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';

type Kind = 'loan' | 'savings';
type Row = [string, React.ReactNode];

interface BaseProduct {
  id: number;
  name: string;
  code: string;
  description?: string;
  is_active: boolean;
  branch_name?: string;
  interest_rate?: string | number | null;
  minimum_amount?: string | null;
  maximum_amount?: string | null;
  min_transaction_amount?: string | null;
  max_transaction_amount?: string | null;
  daily_transaction_limit?: string | null;
  monthly_transaction_limit?: string | null;
  contribution_cycle?: string | null;
  contribution_amount?: string | null;
}

const show = (v: unknown): React.ReactNode =>
  v === null || v === undefined || v === '' ? '—' : (v as React.ReactNode);
const yesNo = (v: boolean | undefined) => (v ? 'Yes' : 'No');
const label = (s: string) => s.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
const account = (name?: string | null) => show(name);

const Card: React.FC<{ title: string; rows: Row[] }> = ({ title, rows }) => (
  <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6">
    <h3 className="text-lg font-semibold text-gray-900 mb-4">{title}</h3>
    <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt className="text-gray-500">{k}</dt>
          <dd className="text-gray-900">{v}</dd>
        </div>
      ))}
    </dl>
  </div>
);

const ProductDetailPage: React.FC<{ kind: Kind }> = ({ kind }) => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const productId = Number(id);
  const basePath = kind === 'loan' ? '/loans/products' : '/savings/products';
  const { hasPageAccess } = usePermission();
  const canOpen = (path: string) => {
    const m = matchRoutePage(path);
    return !m || hasPageAccess(m.module, m.page, m.action);
  };
  const canConfigure = canOpen(`${basePath}/${productId}/config`);
  const canOpenContributions = canOpen(`${basePath}/${productId}/contributions`);

  // Loan: the id is a LoanProduct id; its base Product holds name-level data.
  const loanQuery = useQuery({
    queryKey: ['product-detail', 'loan', productId],
    queryFn: async () => {
      const [lp, fees] = await Promise.all([
        loanService.getProduct(productId),
        loanService.listProductFees(productId).catch(() => [] as LoanProductFee[]),
      ]);
      let base: BaseProduct | null = null;
      try {
        const res = (await apiClient.get(`/products/products/${lp.product}/`)) as {
          data?: BaseProduct;
        } & BaseProduct;
        base = res?.data ?? res;
      } catch {
        base = null;
      }
      return { lp, fees, base };
    },
    enabled: kind === 'loan' && Boolean(productId),
  });

  const savingsQuery = useQuery({
    queryKey: ['product-detail', 'savings', productId],
    queryFn: async () => {
      const res = (await apiClient.get(`/products/products/${productId}/`)) as {
        data?: BaseProduct;
      } & BaseProduct;
      const base: BaseProduct = res?.data ?? res;
      const configs = await getSavingsProductConfig(productId).catch(() => []);
      const config: SavingsProductConfig | undefined = Array.isArray(configs)
        ? configs[0]
        : undefined;
      return { base, config };
    },
    enabled: kind === 'savings' && Boolean(productId),
  });

  const query = kind === 'loan' ? loanQuery : savingsQuery;

  if (query.isLoading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  if (query.error || !query.data) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-gray-900 mb-2">Product Not Found</h2>
          <p className="text-gray-600 mb-4">The product you are looking for does not exist.</p>
          <button
            onClick={() => navigate(basePath)}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors duration-200"
          >
            Back to Products
          </button>
        </div>
      </div>
    );
  }

  let name = '';
  let code = '';
  let description: string | undefined;
  let isActive = false;
  const cards: Array<{ title: string; rows: Row[] }> = [];
  let fees: LoanProductFee[] = [];

  if (kind === 'loan') {
    const {
      lp,
      fees: f,
      base,
    } = loanQuery.data as {
      lp: LoanProduct;
      fees: LoanProductFee[];
      base: BaseProduct | null;
    };
    fees = f;
    name = lp.name;
    code = lp.code;
    description = lp.description;
    isActive = lp.is_active;
    cards.push(
      { title: 'General', rows: [['Branch', show(base?.branch_name)]] },
      {
        title: 'Interest',
        rows: [
          [
            'Default interest rate',
            show(lp.default_interest_rate && `${lp.default_interest_rate}%`),
          ],
          ['Calculation method', label(lp.interest_calculation_method)],
          ['Repayment frequencies', show(lp.allowed_repayment_frequencies?.join(', '))],
        ],
      },
      {
        title: 'Limits',
        rows: [
          ['Minimum amount', show(lp.min_loan_amount)],
          ['Maximum amount', show(lp.max_loan_amount)],
          ['Minimum term', `${lp.min_term_months} ${lp.term_unit}`],
          ['Maximum term', `${lp.max_term_months} ${lp.term_unit}`],
          ['First repayment buffer (days)', lp.first_repayment_buffer_days],
        ],
      },
      {
        title: 'Charges & Penalties',
        rows: [
          [
            'Processing fee',
            lp.processing_fee_type === 'percentage'
              ? `${lp.processing_fee_percentage}%`
              : show(lp.processing_fee_amount),
          ],
          ['Insurance rate', show(lp.insurance_rate && `${lp.insurance_rate}%`)],
          [
            'Late payment penalty',
            lp.late_payment_penalty_type === 'percentage'
              ? `${lp.late_payment_penalty}%`
              : show(lp.late_payment_penalty),
          ],
          ['Grace period (days)', lp.grace_period_days],
        ],
      },
      {
        title: 'Requirements',
        rows: [
          ['Requires approval', yesNo(lp.requires_approval)],
          ['Requires collateral', yesNo(lp.requires_collateral)],
          [
            'Collateral percentage',
            show(lp.collateral_percentage && `${lp.collateral_percentage}%`),
          ],
          ['Requires guarantor', yesNo(lp.requires_guarantor)],
          ['Minimum guarantors', lp.min_guarantors],
        ],
      },
      {
        title: 'GL Account Mappings',
        rows: [
          ['Parent account', account(lp.parent_account_name)],
          ['Disbursement', account(lp.disbursement_account_name)],
          ['Interest income', account(lp.interest_income_account_name)],
          ['Fee income', account(lp.fee_income_account_name)],
          ['Penalty income', account(lp.penalty_income_account_name)],
          ['Insurance income', account(lp.insurance_income_account_name)],
          ['Accrued interest', account(lp.accrued_interest_account_name)],
          ['Unearned interest income', account(lp.unearned_interest_income_account_name)],
          ['Interest write-off expense', account(lp.interest_writeoff_expense_account_name)],
        ],
      }
    );
  } else {
    const { base, config } = savingsQuery.data as {
      base: BaseProduct;
      config?: SavingsProductConfig;
    };
    name = base.name;
    code = base.code;
    description = base.description;
    isActive = base.is_active;
    cards.push(
      { title: 'General', rows: [['Branch', show(base.branch_name)]] },
      {
        title: 'Interest & Contributions',
        rows: [
          ['Interest rate', show(base.interest_rate != null && `${base.interest_rate}%`)],
          ['Contribution cycle', show(base.contribution_cycle)],
          ['Contribution amount', show(base.contribution_amount)],
          ['Savings cycle', config ? yesNo(config.has_savings_cycle) : '—'],
          ['Cycle length (months)', show(config?.cycle_length_months)],
          ['Cycle interest rate', show(config?.cycle_interest_rate)],
        ],
      },
      {
        title: 'Limits',
        rows: [
          ['Minimum balance/amount', show(base.minimum_amount)],
          ['Maximum balance/amount', show(base.maximum_amount)],
          ['Min transaction', show(base.min_transaction_amount)],
          ['Max transaction', show(base.max_transaction_amount)],
          ['Daily limit', show(base.daily_transaction_limit)],
          ['Monthly limit', show(base.monthly_transaction_limit)],
        ],
      },
      {
        title: 'Charges & Penalties',
        rows: [
          ['Cycle break penalty rate', show(config?.cycle_break_penalty_rate)],
          ['First deposit is income', config ? yesNo(config.first_deposit_is_income) : '—'],
          ['Withdrawals need approval', config ? yesNo(config.withdrawal_needs_approval) : '—'],
        ],
      },
      {
        title: 'GL Account Mappings',
        rows: [
          ['Interest expense', account(config?.interest_expense_account_name)],
          ['Penalty income', account(config?.penalty_income_account_name)],
          ['First deposit income', account(config?.first_deposit_income_account_name)],
        ],
      }
    );
  }

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center">
            <button
              onClick={() => navigate(basePath)}
              className="mr-4 p-2 text-gray-600 hover:text-gray-800 transition-colors duration-200"
              aria-label="Back to products"
            >
              <ArrowLeft className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold text-gray-900">{name}</h1>
              <p className="text-gray-600">
                {kind === 'loan' ? 'Loan' : 'Savings'} product · {code}
              </p>
            </div>
            <span
              className={`ml-4 px-3 py-1 rounded-full text-xs font-medium ${
                isActive ? 'bg-green-100 text-green-800' : 'bg-gray-100 text-gray-700'
              }`}
            >
              {isActive ? 'Active' : 'Inactive'}
            </span>
          </div>
          <div className="flex space-x-3">
            {canConfigure && (
              <Link
                to={`${basePath}/${productId}/config`}
                className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors duration-200 flex items-center"
              >
                <Settings2 className="h-4 w-4 mr-2" />
                Configure
              </Link>
            )}
            {kind === 'savings' && canOpenContributions && (
              <Link
                to={`${basePath}/${productId}/contributions`}
                className="bg-white text-gray-700 border border-gray-300 px-4 py-2 rounded-lg hover:bg-gray-50 transition-colors duration-200 flex items-center"
              >
                <Users className="h-4 w-4 mr-2" />
                Contributions
              </Link>
            )}
          </div>
        </div>

        {description && (
          <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6 text-sm text-gray-700">
            {description}
          </div>
        )}

        {cards.map(c => (
          <Card key={c.title} title={c.title} rows={c.rows} />
        ))}

        {kind === 'loan' && (
          <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6">
            <h3 className="text-lg font-semibold text-gray-900 mb-4">Fee Lines</h3>
            {fees.length === 0 ? (
              <p className="text-sm text-gray-500">No fee lines configured.</p>
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-gray-500">
                    <th className="py-2">Name</th>
                    <th className="py-2">Amount</th>
                    <th className="py-2">Charged at</th>
                    <th className="py-2">Income account</th>
                    <th className="py-2">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {fees.map(f => (
                    <tr key={f.id} className="border-t border-gray-100">
                      <td className="py-2">{f.name}</td>
                      <td className="py-2">
                        {f.fee_type === 'percentage' ? `${f.percentage}%` : f.fixed_amount}
                      </td>
                      <td className="py-2">{label(f.posting_trigger)}</td>
                      <td className="py-2">{show(f.gl_income_account_name)}</td>
                      <td className="py-2">{f.is_active ? 'Active' : 'Inactive'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

export default ProductDetailPage;
