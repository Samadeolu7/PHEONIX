// System User Detail Page - read-only view of a staff login account
import React from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Edit, KeyRound, Mail, Building2, Shield, Calendar, User } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { userManagementService } from '../../services/userManagementService';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';

const formatDateTime = (value: string | null | undefined) =>
  value ? new Date(value).toLocaleString() : 'Never';

const UserDetailPage: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const { hasPageAccess } = usePermission();
  const canEditUser = hasPageAccess('users', 'staff-users', 'edit');
  const overridesMatch = matchRoutePage('/admin/user-overrides');
  const canOpenOverrides =
    !overridesMatch ||
    hasPageAccess(overridesMatch.module, overridesMatch.page, overridesMatch.action);

  const {
    data: user,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['system-user', id],
    queryFn: () => userManagementService.getUser(Number(id)),
    enabled: Boolean(id),
  });

  if (isLoading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  if (error || !user) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-gray-900 mb-2">User Not Found</h2>
          <p className="text-gray-600 mb-4">The user you are looking for does not exist.</p>
          <button
            onClick={() => navigate('/admin/users')}
            className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors duration-200"
          >
            Back to Users
          </button>
        </div>
      </div>
    );
  }

  const active = user.is_active && user.is_active_user !== false;

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        {/* Header */}
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center">
            <button
              onClick={() => navigate('/admin/users')}
              className="mr-4 p-2 text-gray-600 hover:text-gray-800 transition-colors duration-200"
              aria-label="Back to users"
            >
              <ArrowLeft className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold text-gray-900">User Details</h1>
              <p className="text-gray-600">System login account</p>
            </div>
          </div>
          <div className="flex space-x-3">
            {canEditUser && (
              <Link
                to="/admin/users"
                className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors duration-200 flex items-center"
              >
                <Edit className="h-4 w-4 mr-2" />
                Edit
              </Link>
            )}
            {canOpenOverrides && (
              <Link
                to={`/admin/user-overrides?user=${user.id}`}
                className="bg-white text-gray-700 border border-gray-300 px-4 py-2 rounded-lg hover:bg-gray-50 transition-colors duration-200 flex items-center"
              >
                <KeyRound className="h-4 w-4 mr-2" />
                Permission overrides
              </Link>
            )}
          </div>
        </div>

        {/* Profile */}
        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6">
          <div className="flex items-center mb-4">
            <div className="h-14 w-14 rounded-full bg-blue-100 flex items-center justify-center mr-4">
              <User className="h-7 w-7 text-blue-600" />
            </div>
            <div>
              <h2 className="text-xl font-semibold text-gray-900">
                {user.full_name || user.username}
              </h2>
              <p className="text-gray-600">@{user.username}</p>
            </div>
            <span
              className={`ml-auto px-3 py-1 rounded-full text-xs font-medium ${
                active ? 'bg-green-100 text-green-800' : 'bg-gray-100 text-gray-700'
              }`}
            >
              {active ? 'Active' : 'Inactive'}
            </span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="flex items-center text-gray-700">
              <Mail className="h-4 w-4 mr-2 text-gray-400" />
              {user.email || 'No email'}
            </div>
            <div className="flex items-center text-gray-700">
              <Building2 className="h-4 w-4 mr-2 text-gray-400" />
              Home branch: {user.branch_name || 'Unassigned'}
            </div>
            {user.is_owner && (
              <div className="flex items-center text-amber-700">
                <Shield className="h-4 w-4 mr-2" />
                Account owner
              </div>
            )}
          </div>
        </div>

        {/* Roles & access */}
        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 mb-6">
          <h3 className="text-lg font-semibold text-gray-900 mb-4 flex items-center">
            <Shield className="h-5 w-5 mr-2 text-gray-500" />
            Roles &amp; Access
          </h3>
          <div className="flex flex-wrap gap-2 mb-4">
            {user.role_names?.length ? (
              user.role_names.map(role => (
                <span
                  key={role}
                  className="px-3 py-1 rounded-full text-xs font-medium bg-blue-100 text-blue-800"
                >
                  {role}
                </span>
              ))
            ) : (
              <span className="text-gray-500 text-sm">No roles assigned</span>
            )}
          </div>
          <p className="text-sm text-gray-600">
            Dashboard: {user.assigned_dashboard_name || 'Default'}
          </p>
        </div>

        {/* Activity */}
        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
          <h3 className="text-lg font-semibold text-gray-900 mb-4 flex items-center">
            <Calendar className="h-5 w-5 mr-2 text-gray-500" />
            Activity
          </h3>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <div>
              <dt className="text-gray-500">Last login</dt>
              <dd className="text-gray-900">{formatDateTime(user.last_login)}</dd>
            </div>
            <div>
              <dt className="text-gray-500">Date joined</dt>
              <dd className="text-gray-900">{formatDateTime(user.date_joined)}</dd>
            </div>
          </dl>
        </div>
      </div>
    </div>
  );
};

export default UserDetailPage;
