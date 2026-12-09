import React from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Edit, ToggleLeft, ToggleRight } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { EntityLink } from '../../components/entities';
import { useToast } from '../../hooks/useToast';
import { serviceItemService } from '../../services/serviceItemService';
import { usePermission } from '../../hooks/usePermissions';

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

const SERVICE_TYPE_LABELS: Record<string, string> = {
  standard: 'Standard',
  inventory_access: 'Inventory Access',
  hybrid: 'Hybrid',
};

const ServiceItemDetailPage: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const numericId = Number(id);
  const queryClient = useQueryClient();
  const { success, error: showError } = useToast();
  const { hasPageAccess } = usePermission();
  const canToggle = hasPageAccess('incomes', 'service-items', 'approve');
  const canEdit = hasPageAccess('incomes', 'service-items', 'edit');

  const {
    data: item,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['service-item', id],
    queryFn: () => serviceItemService.getServiceItem(numericId),
    enabled: Number.isFinite(numericId) && numericId > 0,
  });

  const toggleMutation = useMutation({
    mutationFn: async () => {
      if (item?.is_active) {
        await serviceItemService.deactivateServiceItem(numericId);
        return 'Service item deactivated';
      }
      await serviceItemService.activateServiceItem(numericId);
      return 'Service item activated';
    },
    onSuccess: msg => {
      success(msg);
      queryClient.invalidateQueries({ queryKey: ['service-item', id] });
    },
    onError: () => showError('Failed to update service item status'),
  });

  if (isLoading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  if (error || !item) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-gray-900 mb-2">Service Item Not Found</h2>
          <p className="text-gray-600 mb-4">
            The service item you are looking for does not exist or could not be loaded.
          </p>
          <button
            onClick={() => navigate('/incomes/service-items')}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700"
          >
            Back to Service Items
          </button>
        </div>
      </div>
    );
  }

  const price = Number(item.default_price);

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center">
            <button
              onClick={() => navigate('/incomes/service-items')}
              className="mr-4 p-2 text-gray-600 hover:text-gray-800"
              aria-label="Back to service items"
            >
              <ArrowLeft className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold text-gray-900">{item.name}</h1>
              <p className="text-gray-600">Code: {item.code}</p>
            </div>
            <span
              className={`ml-4 px-2 py-1 text-xs font-semibold rounded-full ${
                item.is_active ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'
              }`}
            >
              {item.is_active ? 'Active' : 'Inactive'}
            </span>
          </div>
          <div className="flex space-x-3">
            {canToggle && (
            <button
              onClick={() => toggleMutation.mutate()}
              disabled={toggleMutation.isPending}
              className="bg-gray-100 text-gray-800 px-4 py-2 rounded-lg hover:bg-gray-200 flex items-center disabled:opacity-50"
            >
              {item.is_active ? (
                <ToggleRight className="h-4 w-4 mr-2" />
              ) : (
                <ToggleLeft className="h-4 w-4 mr-2" />
              )}
              {item.is_active ? 'Deactivate' : 'Activate'}
            </button>
            )}
            {canEdit && (
            <button
              onClick={() => navigate('/incomes/service-items')}
              className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 flex items-center"
            >
              <Edit className="h-4 w-4 mr-2" />
              Edit
            </button>
            )}
          </div>
        </div>

        <div className="bg-white rounded-lg shadow p-6">
          <h3 className="text-lg font-semibold text-gray-900 border-b border-gray-200 pb-2 mb-4">
            Service Item Information
          </h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <Field label="Name">{item.name}</Field>
            <Field label="Code">{item.code}</Field>
            <Field label="Category">
              <EntityLink
                type="incomeCategory"
                id={item.category}
                label={item.category_name || `#${item.category}`}
              />
            </Field>
            <Field label="Default Price">
              ₦
              {(Number.isFinite(price) ? price : 0).toLocaleString(undefined, {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
              })}
            </Field>
            <Field label="Service Type">
              {SERVICE_TYPE_LABELS[item.service_type] ?? item.service_type ?? '—'}
            </Field>
            <Field label="Status">{item.is_active ? 'Active' : 'Inactive'}</Field>
            <Field label="Allows Material Requests">
              {item.allows_material_requests ? 'Yes' : 'No'}
            </Field>
            <Field label="Material Request Limit">{item.material_request_limit ?? '—'}</Field>
            <Field label="Creates Entitlement">{item.creates_entitlement ? 'Yes' : 'No'}</Field>
            <Field label="Description">{item.description || '—'}</Field>
            <div className="md:col-span-2">
              <p className="text-sm font-medium text-gray-500 mb-1">
                Material Request Configuration
              </p>
              <ConfigList config={item.material_request_config} />
            </div>
            <div className="md:col-span-2">
              <p className="text-sm font-medium text-gray-500 mb-1">Entitlement Configuration</p>
              <ConfigList config={item.entitlement_config} />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default ServiceItemDetailPage;
