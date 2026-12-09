// Inventory category detail page - read-only view with its items
import React from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Edit, Tag } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { inventoryService } from '../../services/inventoryService';
import { EntityLink } from '../../components/entities';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <dt className="text-gray-500">{label}</dt>
    <dd className="text-gray-900">{children || '—'}</dd>
  </div>
);

const InventoryCategoryDetailPage: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const { hasPageAccess, resolvePageAccess } = usePermission();
  const canEdit = hasPageAccess('inventory', 'inventory-categories', 'edit');
  const itemsRoute = matchRoutePage('/inventory/items');
  const canSeeItems =
    !itemsRoute || resolvePageAccess(itemsRoute.module, itemsRoute.page, 'view') !== 'deny';

  const {
    data: category,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['inventory-category', id],
    queryFn: () => inventoryService.getCategory(Number(id)),
    enabled: Boolean(id),
  });

  const { data: itemsData } = useQuery({
    queryKey: ['inventory-category-items', id],
    queryFn: () =>
      inventoryService.getItems({
        category: Number(id),
        page_size: 50,
        ordering: '-created_at',
      }),
    enabled: Boolean(id) && canSeeItems,
  });
  const items = itemsData?.results ?? [];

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
          <h2 className="text-2xl font-bold text-gray-900 mb-2">Category Not Found</h2>
          <p className="text-gray-600 mb-4">The category you are looking for does not exist.</p>
          <button
            onClick={() => navigate('/inventory/categories')}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors duration-200"
          >
            Back to Categories
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center">
            <button
              onClick={() => navigate('/inventory/categories')}
              className="mr-4 p-2 text-gray-600 hover:text-gray-800 transition-colors duration-200"
              aria-label="Back to categories"
            >
              <ArrowLeft className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold text-gray-900">{category.name}</h1>
              <p className="text-gray-600">Code: {category.code}</p>
            </div>
          </div>
          {canEdit && (
          <Link
            to="/inventory/categories"
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors duration-200 flex items-center"
          >
            <Edit className="h-4 w-4 mr-2" />
            Edit
          </Link>
          )}
        </div>

        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6">
          <h3 className="text-lg font-semibold text-gray-900 mb-4 flex items-center">
            <Tag className="h-5 w-5 mr-2 text-gray-500" />
            Category Details
          </h3>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <Field label="Name">{category.name}</Field>
            <Field label="Code">{category.code}</Field>
            <Field label="Item type">{category.item_type}</Field>
            <Field label="Branch">
              {category.branch ? (
                <EntityLink
                  type="branch"
                  id={category.branch}
                  label={category.branch_name || `Branch #${category.branch}`}
                />
              ) : null}
            </Field>
            <Field label="Inventory account">
              <EntityLink
                type="glAccount"
                id={category.inventory_account}
                label={category.inventory_account_name}
              />
            </Field>
            <Field label="COGS account">
              <EntityLink
                type="glAccount"
                id={category.cogs_account}
                label={category.cogs_account_name}
              />
            </Field>
            <Field label="Sales account">
              <EntityLink
                type="glAccount"
                id={category.sales_account}
                label={category.sales_account_name}
              />
            </Field>
            <div className="md:col-span-2">
              <Field label="Description">{category.description}</Field>
            </div>
          </dl>
        </div>

        {canSeeItems && (
        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-lg font-semibold text-gray-900">
              Items in this category
              {itemsData ? ` (${itemsData.count})` : ''}
            </h3>
            <Link to="/inventory/items" className="text-sm text-blue-600 hover:underline">
              View all items
            </Link>
          </div>
          {items.length === 0 ? (
            <p className="text-sm text-gray-500">No items in this category.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-gray-50 border-b border-gray-200">
                  <tr>
                    <th className="text-left px-4 py-2 font-medium text-gray-600">SKU</th>
                    <th className="text-left px-4 py-2 font-medium text-gray-600">Name</th>
                    <th className="text-left px-4 py-2 font-medium text-gray-600">Unit</th>
                    <th className="text-right px-4 py-2 font-medium text-gray-600">Stock</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {items.map(item => (
                    <tr key={item.id}>
                      <td className="px-4 py-2 font-mono text-xs text-gray-700">{item.sku}</td>
                      <td className="px-4 py-2">
                        <EntityLink type="inventoryItem" id={item.id} label={item.name} />
                      </td>
                      <td className="px-4 py-2 text-gray-600">{item.unit_of_measure || '—'}</td>
                      <td className="px-4 py-2 text-right text-gray-700">{item.total_stock}</td>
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

export default InventoryCategoryDetailPage;
