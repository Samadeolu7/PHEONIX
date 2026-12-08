/**
 * A reference to a record (client, loan, savings account, staff member ...)
 * that always takes you to that record's detail page.
 *
 *   <EntityLink type="client" id={loan.client} label={loan.client_name} />
 *   <ClientLink id={loan.client} name={loan.client_name} image={loan.client_image} />
 *
 * Renders a real <a> (react-router Link), so ctrl/middle-click opens a new
 * tab. Falls back to plain text when:
 *   - there is no id;
 *   - the permission matrix definitively denies the target page;
 *   - `branchId` is given and the user can't act in that branch (records
 *     live in the customer's branch; non-global staff can only open records
 *     in their home branch or the branch they are acting in).
 *
 * Clicks don't bubble, so it is safe inside table rows that navigate on click.
 *
 * Staff app only — never use in src/portal.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../../contexts/AuthContext';
import { usePermission } from '../../hooks/usePermissions';
import { matchRoutePage } from '../../config/routeToPageMap';
import { ClientAvatar, type ClientAvatarSize } from '../ui/ClientAvatar';
import { entityPath, type EntityId, type EntityType } from './entityRegistry';

export interface EntityLinkProps {
  type: EntityType;
  id: EntityId | null | undefined;
  label: React.ReactNode;
  /** Branch the record belongs to, when known — enables the acting-branch check. */
  branchId?: EntityId | null;
  /** Show a ClientAvatar before the label (photo URL, or null for initials). */
  avatar?: string | null;
  avatarSize?: ClientAvatarSize;
  /** Smaller grey text under the label, e.g. a client code or account number. */
  secondary?: React.ReactNode;
  className?: string;
  title?: string;
}

const EMPTY = '—';

function useCanOpen(
  path: string | null,
  branchId: EntityId | null | undefined
): {
  allowed: boolean;
  reason?: string;
} {
  const { resolvePageAccess, hasGlobalScope } = usePermission();
  const { user, activeBranch } = useAuth();

  if (!path) return { allowed: false };

  const mapping = matchRoutePage(path);
  if (mapping && resolvePageAccess(mapping.module, mapping.page, 'view') === 'deny') {
    return { allowed: false };
  }

  if (branchId != null && branchId !== '' && !hasGlobalScope()) {
    const target = String(branchId);
    const actingIn = [user?.branch_id, activeBranch?.id]
      .filter(b => b != null && b !== '')
      .map(String);
    if (!actingIn.includes(target)) {
      return { allowed: false, reason: 'Belongs to another branch' };
    }
  }

  return { allowed: true };
}

export function EntityLink({
  type,
  id,
  label,
  branchId,
  avatar,
  avatarSize = 'xs',
  secondary,
  className = '',
  title,
}: EntityLinkProps) {
  const hasId = id != null && id !== '';
  const path = hasId ? entityPath(type, id) : null;
  const { allowed, reason } = useCanOpen(path, branchId);

  const text = label == null || label === '' ? EMPTY : label;
  const labelName = typeof label === 'string' ? label : '';

  const body = (
    <>
      {avatar !== undefined && <ClientAvatar image={avatar} name={labelName} size={avatarSize} />}
      <span className="min-w-0">
        <span className="entity-link__label">{text}</span>
        {secondary != null && secondary !== '' && (
          <span className="block text-xs text-gray-500">{secondary}</span>
        )}
      </span>
    </>
  );

  const layout = avatar !== undefined ? 'inline-flex items-center gap-2' : '';

  if (!allowed || !path) {
    return (
      <span className={`${layout} ${className}`.trim()} title={reason ?? title}>
        {body}
      </span>
    );
  }

  return (
    <Link
      to={path}
      title={title}
      onClick={e => e.stopPropagation()}
      className={`${layout} hover:text-blue-600 hover:underline focus-visible:underline focus-visible:outline-none ${className}`.trim()}
    >
      {body}
    </Link>
  );
}

type Shortcut = Omit<EntityLinkProps, 'type' | 'label' | 'avatar'>;

export function ClientLink({
  name,
  image,
  ...rest
}: Shortcut & { name: React.ReactNode; image?: string | null }) {
  // image === undefined → no avatar; null/'' → initials avatar.
  return <EntityLink type="client" label={name} avatar={image} {...rest} />;
}

export function LoanLink({ number, ...rest }: Shortcut & { number: React.ReactNode }) {
  return <EntityLink type="loan" label={number} {...rest} />;
}

export function SavingsAccountLink({ number, ...rest }: Shortcut & { number: React.ReactNode }) {
  return <EntityLink type="savingsAccount" label={number} {...rest} />;
}

export function TransactionLink({ label, ...rest }: Shortcut & { label: React.ReactNode }) {
  return <EntityLink type="transaction" label={label} {...rest} />;
}

export function StaffLink({ name, ...rest }: Shortcut & { name: React.ReactNode }) {
  return <EntityLink type="staff" label={name} {...rest} />;
}
