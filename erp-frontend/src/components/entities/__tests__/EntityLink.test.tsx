import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';

const perm = {
  verdict: 'allow' as 'allow' | 'deny' | 'unknown',
  global: false,
};
const auth = {
  user: { branch_id: '1' } as { branch_id?: string } | null,
  activeBranch: null as { id: number; name: string } | null,
};

vi.mock('../../../hooks/usePermissions', () => ({
  usePermission: () => ({
    resolvePageAccess: () => perm.verdict,
    hasGlobalScope: () => perm.global,
  }),
}));
vi.mock('../../../contexts/AuthContext', () => ({
  useAuth: () => auth,
}));

import { EntityLink, ClientLink } from '../EntityLink';
import { ENTITY_ROUTES, entityPath, type EntityType } from '../entityRegistry';
import { matchRoutePage } from '../../../config/routeToPageMap';

const renderIn = (ui: React.ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>);

beforeEach(() => {
  perm.verdict = 'allow';
  perm.global = false;
  auth.user = { branch_id: '1' };
  auth.activeBranch = null;
});

describe('EntityLink', () => {
  it('links to the entity detail page', () => {
    renderIn(<EntityLink type="client" id={42} label="Ada Obi" />);
    expect(screen.getByRole('link', { name: 'Ada Obi' })).toHaveAttribute('href', '/clients/42');
  });

  it('renders plain text when there is no id', () => {
    renderIn(<EntityLink type="loan" id={null} label="LN-001" />);
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.getByText('LN-001')).toBeInTheDocument();
  });

  it('renders a dash when there is no label', () => {
    renderIn(<EntityLink type="loan" id={3} label={null} />);
    expect(screen.getByRole('link', { name: '—' })).toBeInTheDocument();
  });

  it('renders plain text when the page is denied', () => {
    perm.verdict = 'deny';
    renderIn(<EntityLink type="client" id={42} label="Ada Obi" />);
    expect(screen.queryByRole('link')).toBeNull();
  });

  it('still links when the permission matrix has no entry (unknown)', () => {
    perm.verdict = 'unknown';
    renderIn(<EntityLink type="client" id={42} label="Ada Obi" />);
    expect(screen.getByRole('link')).toBeInTheDocument();
  });

  it('does not bubble clicks to a clickable parent row', () => {
    const rowClick = vi.fn();
    renderIn(
      <div onClick={rowClick}>
        <EntityLink type="client" id={42} label="Ada Obi" />
      </div>
    );
    fireEvent.click(screen.getByRole('link'));
    expect(rowClick).not.toHaveBeenCalled();
  });

  describe('acting branch', () => {
    it('links to records in the home branch', () => {
      renderIn(<EntityLink type="client" id={1} label="A" branchId={1} />);
      expect(screen.getByRole('link')).toBeInTheDocument();
    });

    it('links to records in the branch being acted in', () => {
      auth.activeBranch = { id: 7, name: 'Ikeja' };
      renderIn(<EntityLink type="client" id={1} label="A" branchId={7} />);
      expect(screen.getByRole('link')).toBeInTheDocument();
    });

    it('does not link to another branch for non-global staff', () => {
      renderIn(<EntityLink type="client" id={1} label="A" branchId={9} />);
      expect(screen.queryByRole('link')).toBeNull();
      expect(screen.getByTitle('Belongs to another branch')).toBeInTheDocument();
    });

    it('links to any branch for global-scope users', () => {
      perm.global = true;
      renderIn(<EntityLink type="client" id={1} label="A" branchId={9} />);
      expect(screen.getByRole('link')).toBeInTheDocument();
    });
  });

  it('ClientLink shows the avatar initial and links', () => {
    renderIn(<ClientLink id={5} name="Bola" image={null} />);
    const link = screen.getByRole('link');
    expect(link).toHaveAttribute('href', '/clients/5');
    expect(link.textContent).toContain('B');
  });
});

describe('entity registry', () => {
  it('every entity route is registered in ROUTE_TO_PAGE', () => {
    const missing = (Object.keys(ENTITY_ROUTES) as EntityType[]).filter(
      t => matchRoutePage(entityPath(t, 1)) == null
    );
    expect(missing).toEqual([]);
  });
});
