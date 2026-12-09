import React from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { EntityLink } from '../../components/entities';
import { incomeCategoryService } from '../../services/incomeCategoryService';
import { serviceItemService } from '../../services/serviceItemService';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';

const formatKey = (k: string) => k.replace(/_/g, ' ').replace(/^\w/, c => c.toUpperCase());

const renderValue = (v: unknown): string => {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'boolean') return v ? 'Yes' : 'No';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
};

const ConfigList: React.FC<{ config: unknown }> = ({ config }) => {
  if (!config || typeof config !== 'object' || Object.keys(config as object).length === 0) {
    return <p className="text-gray-900">—</p>;
  }
  return (
    <dl className="space-y-1">
      {Object.entries(config as Record<string, unknown>).map(([k, v]) => (
        <div key={k} className="flex gap-2 text-sm">
          <dt className="font-medium text-gray-500">{formatKey(k)}:</dt>
          <dd className="text-gray-900 break-all">{renderValue(v)}</dd>
        </div>
      ))}
    </dl>
  );
};

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <p className="text-sm font-medium text-gray-500">{label}</p>
    <div className="text-gray-900">{children}</div>
  </div>
);

const IncomeCategoryDetailPage: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const numericId = Number(id);
  const { resolvePageAccess } = usePermission();
  const itemsRoute = matchRoutePage('/incomes/service-items');
  const canSeeServiceItems =
    !itemsRoute || resolvePageAccess(itemsRoute.module, itemsRoute.page, 'view') !== 'deny';

  const {
    data: category,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['income-category', id],
    queryFn: () => incomeCategoryService.getIncomeCategory(numericId),
    enabled: Number.isFinite(numericId) && numericId > 0,
  });

  const parentId = category?.parent_category ?? null;
  const { data: parent } = useQuery({
    queryKey: ['income-category', String(parentId)],
    queryFn: () => incomeCategoryService.getIncomeCategory(parentId as number),
    enabled: parentId !== null,
  });

  const { data: items, isLoading: itemsLoading } = useQuery({
    queryKey: ['income-category-service-items', id],
    queryFn: () => serviceItemService.getServiceItems({ category: numericId, page_size: 50 }),
    enabled: Number.isFinite(numericId) && numericId > 0 && canSeeServiceItems,
  });

  if (isLoading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  if (error || !category) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-gray-900 mb-2">Income Category Not Found</h2>
          <p className="text-gray-600 mb-4">
            The income category you are looking for does not exist or could not be loaded.
          </p>
          <button
            onClick={() => navigate('/incomes/categories')}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700"
          >
            Back to Income Categories
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div className="flex items-center mb-6">
          <button
            onClick={() => navigate('/incomes/categories')}
            className="mr-4 p-2 text-gray-600 hover:text-gray-800"
            aria-label="Back to income categories"
          >
            <ArrowLeft className="h-5 w-5" />
          </button>
          <div>
            <h1 className="text-2xl font-bold text-gray-900">{category.name}</h1>
            <p className="text-gray-600">Code: {category.code}</p>
          </div>
          <span
            className={`ml-4 px-2 py-1 text-xs font-semibold rounded-full ${
              category.is_active ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'
            }`}
          >
            {category.is_active ? 'Active' : 'Inactive'}
          </span>
        </div>

        <div className="bg-white rounded-lg shadow p-6 mb-6">
          <h3 className="text-lg font-semibold text-gray-900 border-b border-gray-200 pb-2 mb-4">
            Category Information
          </h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <Field label="Name">{category.name}</Field>
            <Field label="Code">{category.code}</Field>
            <Field label="Income Account">
              <EntityLink
                type="glAccount"
                id={category.income_account}
                label={`#${category.income_account}`}
              />
            </Field>
            <Field label="Parent Category">
              {parentId !== null ? (
                <EntityLink
                  type="incomeCategory"
                  id={parentId}
                  label={parent?.name ?? `#${parentId}`}
                />
              ) : (
                '—'
              )}
            </Field>
            <Field label="Status">{category.is_active ? 'Active' : 'Inactive'}</Field>
            <Field label="Description">{category.description || '—'}</Field>
            <div className="md:col-span-2">
              <p className="text-sm font-medium text-gray-500 mb-1">Behavior Configuration</p>
              <ConfigList config={category.behavior_config} />
            </div>
          </div>
        </div>

        {canSeeServiceItems && (
        <div className="bg-white rounded-lg shadow p-6">
          <div className="flex items-center justify-between border-b border-gray-200 pb-2 mb-4">
            <h3 className="text-lg font-semibold text-gray-900">Service Items</h3>
            <Link to="/incomes/service-items" className="text-sm text-blue-600 hover:underline">
              View all
            </Link>
          </div>
          {itemsLoading ? (
            <p className="text-gray-500 text-sm">Loading...</p>
          ) : !items || items.results.length === 0 ? (
            <p className="text-gray-500 text-sm">No service items in this category.</p>
          ) : (
            <table className="min-w-full divide-y divide-gray-200">
              <thead>
                <tr className="text-left text-xs font-medium text-gray-500 uppercase">
                  <th className="py-2">Name</th>
                  <th className="py-2">Code</th>
                  <th className="py-2">Default Price</th>
                  <th className="py-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100 text-sm">
                {items.results.map(item => (
                  <tr key={item.id}>
                    <td className="py-2">
                      <EntityLink type="serviceItem" id={item.id} label={item.name} />
                    </td>
                    <td className="py-2">{item.code}</td>
                    <td className="py-2">
                      ₦
                      {Number(item.default_price).toLocaleString(undefined, {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2,
                      })}
                    </td>
                    <td className="py-2">{item.is_active ? 'Active' : 'Inactive'}</td>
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

export default IncomeCategoryDetailPage;
