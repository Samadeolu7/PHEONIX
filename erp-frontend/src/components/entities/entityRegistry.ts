/**
 * Where each kind of record lives in the staff app.
 *
 * EntityLink uses this to turn a name/number shown anywhere (a list cell, a
 * detail header, an approval queue) into a link to that record's detail page.
 * To make a new entity clickable everywhere it is shown, add it here; the
 * permission check comes from ROUTE_TO_PAGE, so the route must also be listed
 * in config/routeToPageMap.ts.
 *
 * Staff app only: the client portal (src/portal) must never link to these.
 */

export type EntityId = string | number;

export const ENTITY_ROUTES = {
  client: (id: EntityId) => `/clients/${id}`,
  loan: (id: EntityId) => `/loans/accounts/${id}`,
  savingsAccount: (id: EntityId) => `/savings/accounts/${id}`,
  transaction: (id: EntityId) => `/transactions/${id}`,
  journalVoucher: (id: EntityId) => `/accounting/journal-vouchers/${id}`,
  glAccount: (id: EntityId) => `/accounts/${id}/ledger`,
  staff: (id: EntityId) => `/hr/staff/${id}/view`,
  user: (id: EntityId) => `/admin/users/${id}`,
  supplier: (id: EntityId) => `/procurement/suppliers/${id}/view`,
  inventoryItem: (id: EntityId) => `/inventory/items/${id}/view`,
  loanProduct: (id: EntityId) => `/loans/products/${id}`,
  savingsProduct: (id: EntityId) => `/savings/products/${id}`,
  receivable: (id: EntityId) => `/receivables/${id}/view`,
  payable: (id: EntityId) => `/liabilities/payables/${id}`,
  expense: (id: EntityId) => `/expenses/${id}`,
  asset: (id: EntityId) => `/assets/${id}`,
  bank: (id: EntityId) => `/banks/${id}`,
  bankAccount: (id: EntityId) => `/banks/accounts/${id}`,
  collectionSheet: (id: EntityId) => `/cash-management/collection-sheets/${id}`,
} as const;

export type EntityType = keyof typeof ENTITY_ROUTES;

export function entityPath(type: EntityType, id: EntityId): string {
  return ENTITY_ROUTES[type](encodeURIComponent(String(id)));
}
