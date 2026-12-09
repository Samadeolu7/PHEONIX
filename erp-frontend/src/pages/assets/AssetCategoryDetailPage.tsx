// Asset Category Detail Page - read-only view of a category and its assets
import React from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, Edit } from 'lucide-react';
import { assetCategoryService, fixedAssetService } from '../../services/assetsService';
import { EntityLink } from '../../components/entities';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';

const formatCurrency = (amount: string | number | null | undefined) =>
  `₦${parseFloat(amount?.toString() || '0').toLocaleString('en-NG', { minimumFractionDigits: 2 })}`;

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <dt className="text-sm font-medium text-gray-500">{label}</dt>
    <dd className="mt-1 text-sm text-gray-900">{children || '—'}</dd>
  </div>
);

const AssetCategoryDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const categoryId = Number(id);
  const { hasPageAccess, resolvePageAccess } = usePermission();
  const editMatch = matchRoutePage(`/assets/categories/${categoryId}/edit`);
  const canEdit = !editMatch || hasPageAccess(editMatch.module, editMatch.page, editMatch.action);
  const relatedMatch = matchRoutePage('/assets');
  const canSeeRelated =
    !relatedMatch || resolvePageAccess(relatedMatch.module, relatedMatch.page, 'view') !== 'deny';

  const {
    data: category,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['asset-category', categoryId],
    queryFn: () => assetCategoryService.getById(categoryId),
    enabled: Boolean(id),
  });

  const { data: assets, isLoading: assetsLoading } = useQuery({
    queryKey: ['asset-category-assets', categoryId],
    queryFn: () =>
      fixedAssetService.getAll({ category: categoryId, page_size: 20, ordering: '-created_at' }),
    enabled: Boolean(id) && Boolean(category) && canSeeRelated,
  });

  const back = (
    <Link
      to="/assets/categories"
      className="inline-flex items-center text-sm text-gray-600 hover:text-gray-900"
    >
      <ArrowLeft className="h-4 w-4 mr-1" /> Back to asset categories
    </Link>
  );

  if (isLoading) {
    return <div className="p-6 text-gray-500">Loading asset category...</div>;
  }

  if (error || !category) {
    return (
      <div className="p-6 space-y-4">
        {back}
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-red-700">
          {error ? 'Failed to load asset category.' : 'Asset category not found.'}
        </div>
      </div>
    );
  }

  const gl = (accountId?: number | null, name?: string | null) =>
    accountId ? (
      <EntityLink type="glAccount" id={accountId} label={name || `#${accountId}`} />
    ) : null;

  return (
    <div className="p-6 space-y-6">
      {back}

      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">{category.name}</h1>
          <p className="text-sm text-gray-500">Code: {category.code}</p>
        </div>
        <div className="flex items-center gap-3">
          <span className="px-3 py-1 rounded-full text-xs font-medium bg-blue-100 text-blue-800">
            {category.asset_count ?? 0} asset{category.asset_count === 1 ? '' : 's'}
          </span>
          {canEdit && (
            <Link
              to={`/assets/categories/${category.id}/edit`}
              className="inline-flex items-center px-4 py-2 rounded-lg bg-blue-600 text-white text-sm hover:bg-blue-700"
            >
              <Edit className="h-4 w-4 mr-2" /> Edit
            </Link>
          )}
        </div>
      </div>

      <div className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4">GL accounts</h2>
        <dl className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <Field label="Asset account">
            {gl(category.asset_account, category.asset_account_name)}
          </Field>
          <Field label="Depreciation expense account">
            {gl(category.depreciation_account, category.depreciation_account_name)}
          </Field>
          <Field label="Accumulated depreciation account">
            {gl(
              category.accumulated_depreciation_account,
              category.accumulated_depreciation_account_name
            )}
          </Field>
          <Field label="Maintenance expense account">
            {gl(category.maintenance_expense_account, category.maintenance_expense_account_name)}
          </Field>
        </dl>
      </div>

      <div className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4">
          Details and depreciation defaults
        </h2>
        <dl className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <Field label="Description">{category.description}</Field>
          <Field label="Depreciation method">
            <span className="capitalize">
              {String(category.default_depreciation_method || '').replace(/_/g, ' ')}
            </span>
          </Field>
          <Field label="Useful life">
            {category.default_useful_life_years != null
              ? `${category.default_useful_life_years} years`
              : null}
          </Field>
          <Field label="Salvage value">
            {category.default_salvage_value_percentage != null
              ? `${category.default_salvage_value_percentage}%`
              : null}
          </Field>
          <Field label="Assets">{String(category.asset_count ?? 0)}</Field>
        </dl>
      </div>

      {canSeeRelated && (
        <div className="bg-white rounded-lg shadow p-6">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-lg font-semibold text-gray-900">Assets in this category</h2>
            <Link to="/assets" className="text-sm text-blue-600 hover:underline">
              View all
            </Link>
          </div>
          {assetsLoading ? (
            <p className="text-sm text-gray-500">Loading assets...</p>
          ) : !assets?.results?.length ? (
            <p className="text-sm text-gray-500">No assets in this category.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-gray-200 text-sm">
                <thead>
                  <tr className="text-left text-xs uppercase text-gray-500">
                    <th className="py-2 pr-4">Number</th>
                    <th className="py-2 pr-4">Name</th>
                    <th className="py-2 pr-4">Status</th>
                    <th className="py-2 text-right">Book value</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {assets.results.map(a => (
                    <tr key={a.id}>
                      <td className="py-2 pr-4">
                        <EntityLink type="asset" id={a.id} label={a.asset_number} />
                      </td>
                      <td className="py-2 pr-4">{a.name}</td>
                      <td className="py-2 pr-4 capitalize">
                        {a.status_display || String(a.status).replace(/_/g, ' ')}
                      </td>
                      <td className="py-2 text-right">
                        {formatCurrency(a.book_value ?? a.current_value)}
                      </td>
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

export default AssetCategoryDetailPage;
