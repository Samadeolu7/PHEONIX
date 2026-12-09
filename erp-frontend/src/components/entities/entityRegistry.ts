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

  // Administration
  branch: (id: EntityId) => `/admin/branches/${id}/view`,

  // Sales & income
  invoice: (id: EntityId) => `/sales/invoices/${id}/view`,
  entitlement: (id: EntityId) => `/incomes/entitlements/${id}/view`,
  feeStructure: (id: EntityId) => `/incomes/fee-structures/${id}/view`,
  discountProgram: (id: EntityId) => `/discounts/programs/${id}`,
  discountApplication: (id: EntityId) => `/discounts/applications/${id}`,

  // HR
  payrollRun: (id: EntityId) => `/hr/payroll/${id}/view`,
  payslip: (id: EntityId) => `/hr/payslips/${id}`,
  staffIou: (id: EntityId) => `/hr/ious/${id}/view`,
  leaveRequest: (id: EntityId) => `/hr/leave-requests/${id}/view`,
  attendance: (id: EntityId) => `/hr/attendance/${id}/view`,
  bonusDeduction: (id: EntityId) => `/hr/bonus-deduction/${id}/view`,

  // Procurement
  requisition: (id: EntityId) => `/procurement/requisitions/${id}/view`,
  quote: (id: EntityId) => `/procurement/quotes/${id}/view`,
  purchaseOrder: (id: EntityId) => `/procurement/orders/${id}/view`,
  grn: (id: EntityId) => `/procurement/grn/${id}/view`,
  purchaseReturn: (id: EntityId) => `/procurement/returns/${id}/view`,

  // Inventory
  salesOrder: (id: EntityId) => `/inventory/sales-orders/${id}`,
  stockTransfer: (id: EntityId) => `/inventory/transfers/${id}`,
  materialRequest: (id: EntityId) => `/inventory/material-requests/${id}`,
  stockAdjustment: (id: EntityId) => `/inventory/adjustments/${id}`,
  stockAllocation: (id: EntityId) => `/inventory/allocations/${id}`,
  physicalCount: (id: EntityId) => `/inventory/physical-counts/${id}`,
  officeUseRequest: (id: EntityId) => `/inventory/office-use-requests/${id}`,

  // Expenses & assets
  expenseVoucher: (id: EntityId) => `/expenses/vouchers/${id}`,
  prepaidExpense: (id: EntityId) => `/expenses/prepaid/${id}`,
  resource: (id: EntityId) => `/expenses/resources/${id}`,
  resourceConsumption: (id: EntityId) => `/expenses/resource-consumption/${id}`,
  assetAcquisition: (id: EntityId) => `/assets/acquisitions/${id}`,
  assetPurchase: (id: EntityId) => `/assets/purchases/${id}`,
  assetMaintenance: (id: EntityId) => `/assets/maintenance/${id}`,

  // Treasury & banking
  bankReconciliation: (id: EntityId) => `/banks/reconciliations/${id}`,
  budgetPeriod: (id: EntityId) => `/budgets/periods/${id}`,
  borrowing: (id: EntityId) => `/treasury/borrowings/${id}`,
  pettyCashFund: (id: EntityId) => `/treasury/petty-cash/funds/${id}`,
  pettyCashReplenishment: (id: EntityId) => `/treasury/petty-cash/replenishments/${id}`,
  pettyCashVoucher: (id: EntityId) => `/treasury/petty-cash/vouchers/${id}`,

  // Setup records, tills & inter-branch
  expenseCategory: (id: EntityId) => `/expenses/categories/${id}/view`,
  assetCategory: (id: EntityId) => `/assets/categories/${id}/view`,
  inventoryCategory: (id: EntityId) => `/inventory/categories/${id}/view`,
  stockLocation: (id: EntityId) => `/inventory/locations/${id}/view`,
  writeOff: (id: EntityId) => `/inventory/write-offs/${id}`,
  cashierAccount: (id: EntityId) => `/treasury/cashier-accounts/${id}`,
  interbranchTransfer: (id: EntityId) => `/accounting/interbranch-transfers/${id}`,
  incomeCategory: (id: EntityId) => `/incomes/categories/${id}`,
  serviceItem: (id: EntityId) => `/incomes/service-items/${id}`,
} as const;

export type EntityType = keyof typeof ENTITY_ROUTES;

export function entityPath(type: EntityType, id: EntityId): string {
  return ENTITY_ROUTES[type](encodeURIComponent(String(id)));
}

/**
 * Entity type for a Django model name (lower-case, as ContentType.model
 * returns it), for generic references such as a payable's vendor. Returns
 * null for models without a detail page, so callers render plain text
 * instead of linking an id to the wrong kind of page.
 */
const MODEL_ENTITY_TYPES: Record<string, EntityType> = {
  client: 'client',
  supplier: 'supplier',
  staff: 'staff',
  user: 'user',
  bank: 'bank',
  bankaccount: 'bankAccount',
};

export function entityTypeForModel(model: string | null | undefined): EntityType | null {
  return (model && MODEL_ENTITY_TYPES[model.toLowerCase()]) || null;
}
