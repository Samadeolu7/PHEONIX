// Stock location detail page - read-only view with stock held there
import React from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, MapPin } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { inventoryService } from '../../services/inventoryService';
import { EntityLink } from '../../components/entities';
import { formatCurrency } from '../../utils/formatters';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <dt className="text-gray-500">{label}</dt>
    <dd className="text-gray-900">{children || '—'}</dd>
  </div>
);

const StockLocationDetailPage: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const { resolvePageAccess } = usePermission();
  const itemsRoute = matchRoutePage('/inventory/items');
  const canSeeStock =
    !itemsRoute || resolvePageAccess(itemsRoute.module, itemsRoute.page, 'view') !== 'deny';

  const {
    data: location,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['stock-location', id],
    queryFn: () => inventoryService.getLocation(Number(id)),
    enabled: Boolean(id),
  });

  const { data: stockData } = useQuery({
    queryKey: ['stock-location-stock', id],
    queryFn: () =>
      inventoryService.getStockLevels({
        location: Number(id),
        page_size: 50,
        ordering: 'item_name',
      }),
    enabled: Boolean(id) && canSeeStock,
  });
  const stock = stockData?.results ?? [];

  if (isLoading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  if (error || !location) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-gray-900 mb-2">Location Not Found</h2>
          <p className="text-gray-600 mb-4">
            The stock location you are looking for does not exist.
          </p>
          <button
            onClick={() => navigate('/inventory/locations')}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors duration-200"
          >
            Back to Locations
          </button>
        </div>
      </div>
    );
  }

  const active = location.is_active !== false;

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div className="flex items-center mb-6">
          <button
            onClick={() => navigate('/inventory/locations')}
            className="mr-4 p-2 text-gray-600 hover:text-gray-800 transition-colors duration-200"
            aria-label="Back to locations"
          >
            <ArrowLeft className="h-5 w-5" />
          </button>
          <div>
            <h1 className="text-2xl font-bold text-gray-900">{location.name}</h1>
            {location.code && <p className="text-gray-600">Code: {location.code}</p>}
          </div>
          <span
            className={`ml-auto px-3 py-1 rounded-full text-xs font-medium ${
              active ? 'bg-green-100 text-green-800' : 'bg-gray-100 text-gray-700'
            }`}
          >
            {active ? 'Active' : 'Inactive'}
          </span>
        </div>

        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6">
          <h3 className="text-lg font-semibold text-gray-900 mb-4 flex items-center">
            <MapPin className="h-5 w-5 mr-2 text-gray-500" />
            Location Details
          </h3>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <Field label="Name">{location.name}</Field>
            <Field label="Code">{location.code}</Field>
            <Field label="Type">
              <span className="capitalize">{location.location_type}</span>
            </Field>
            <Field label="Branch">
              {location.branch ? (
                <EntityLink
                  type="branch"
                  id={location.branch}
                  label={location.branch_name || `Branch #${location.branch}`}
                />
              ) : null}
            </Field>
            <div className="md:col-span-2">
              <Field label="Address">{location.address}</Field>
            </div>
          </dl>
        </div>

        {canSeeStock && (
        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-lg font-semibold text-gray-900">
              Stock at this location{stockData ? ` (${stockData.count})` : ''}
            </h3>
          </div>
          {stock.length === 0 ? (
            <p className="text-sm text-gray-500">No stock held at this location.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-gray-50 border-b border-gray-200">
                  <tr>
                    <th className="text-left px-4 py-2 font-medium text-gray-600">Item</th>
                    <th className="text-right px-4 py-2 font-medium text-gray-600">Quantity</th>
                    <th className="text-right px-4 py-2 font-medium text-gray-600">Value</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {stock.map(row => (
                    <tr key={row.id}>
                      <td className="px-4 py-2">
                        <EntityLink type="inventoryItem" id={row.item} label={row.item_name} />
                        <div className="text-xs text-gray-400">{row.item_sku}</div>
                      </td>
                      <td className="px-4 py-2 text-right text-gray-700">
                        {row.quantity_on_hand ?? '—'}
                      </td>
                      <td className="px-4 py-2 text-right text-gray-700">
                        {row.total_value != null ? formatCurrency(Number(row.total_value)) : '—'}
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
    </div>
  );
};

export default StockLocationDetailPage;
