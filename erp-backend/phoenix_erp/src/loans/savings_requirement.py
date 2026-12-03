"""
Savings a client must hold for a loan, and keep holding while it is open.

Rules:
  - A loan product's own active LoanProductSavingsRequirement rows apply
    (e.g. "10% of the loan amount in Regular Savings").
  - A product with none falls back to LOAN_DEFAULT_SAVINGS_REQUIREMENT_PERCENT
    (default 10%) of the loan amount, counted across all the client's savings.
    Requirements are cloned per branch only when a branch is created, so a
    branch's copy of a product could otherwise end up with no rule at all.
  - Measured against the loan amount (approved, else requested).
  - Checked when the application is created, again at approval and at
    disbursement (after the fees taken from savings at that step), and held
    as a lien: while a loan is open, savings withdrawals may not take the
    client below it.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from django.conf import settings
from django.core.exceptions import ValidationError

# Savings account statuses whose balance counts (see loans/services.py).
COUNTABLE_STATUSES = ('active', 'dormant')
# Loans that hold a lien on the client's savings.
OPEN_LOAN_STATUSES = ('approved', 'disbursed', 'active', 'defaulted')


def default_percent() -> Decimal:
    return Decimal(str(getattr(settings, 'LOAN_DEFAULT_SAVINGS_REQUIREMENT_PERCENT', '10')))


@dataclass
class Requirement:
    label: str                    # e.g. "Regular Savings"
    savings_product: Optional[object]  # products.Product, or None = all savings
    amount: Decimal               # minimum balance required
    source: str                   # 'product' or 'default'

    @property
    def key(self):
        sp = self.savings_product
        return (sp.code, sp.product_type) if sp is not None else None


def loan_amount_of(loan) -> Decimal:
    return loan.approved_amount or loan.requested_amount or Decimal('0')


def requirements_for(loan_product, loan_amount: Decimal) -> list[Requirement]:
    reqs = list(
        loan_product.savings_requirements.filter(is_active=True).select_related('savings_product')
    )
    if reqs:
        return [
            Requirement(r.savings_product.name, r.savings_product, r.required_amount(loan_amount), 'product')
            for r in reqs
        ]
    pct = default_percent()
    if pct <= 0:
        return []
    amount = (Decimal(loan_amount) * pct / Decimal('100')).quantize(Decimal('0.01'))
    return [Requirement('savings', None, amount, 'default')]


def _counted_accounts(client, key):
    from savings.models import SavingsAccount

    qs = SavingsAccount.objects.filter(client=client, status__in=COUNTABLE_STATUSES).select_related('account', 'product')
    if key is not None:
        code, ptype = key
        qs = qs.filter(product__code=code, product__product_type=ptype)
    return list(qs)


def _counts(savings_account, key) -> bool:
    if key is None:
        return True
    p = savings_account.product
    return (p.code, p.product_type) == key


def savings_balance(client, key) -> Decimal:
    return sum((a.current_balance for a in _counted_accounts(client, key)), Decimal('0.00'))


def check_savings_requirement(client, loan_product, loan_amount: Decimal,
                              less: Decimal = Decimal('0')) -> None:
    """
    Raise ValidationError (one message per unmet requirement) unless the
    client's savings, minus ``less`` (fees about to be taken from savings),
    meets every requirement for this loan.
    """
    errors = []
    for req in requirements_for(loan_product, Decimal(loan_amount)):
        balance = savings_balance(client, req.key)
        after = balance - less
        if after < req.amount:
            what = (
                f"{req.label} balance" if req.source == 'product'
                else f"savings balance ({default_percent():g}% of the loan amount)"
            )
            fees = f" after ₦{less:,.2f} in fees" if less > 0 else ""
            errors.append(
                f"Insufficient {what}: required ₦{req.amount:,.2f}, "
                f"available ₦{after:,.2f}{fees} (short by ₦{req.amount - after:,.2f})."
            )
    if errors:
        raise ValidationError(errors)


def check_loan_savings(loan, trigger: str) -> None:
    """Recheck a loan's savings requirement at approval/disbursement, net of that step's fees."""
    from .services import unposted_fee_total

    check_savings_requirement(
        loan.client, loan.product, loan_amount_of(loan),
        less=unposted_fee_total(loan, trigger),
    )


# ── Lien on withdrawals ──────────────────────────────────────────────────────

def _open_loans(client, exclude_loan_id=None):
    from .models import LoanAccount

    qs = LoanAccount.objects.filter(client=client, status__in=OPEN_LOAN_STATUSES).select_related('product')
    if exclude_loan_id:
        qs = qs.exclude(pk=exclude_loan_id)
    return list(qs)


def held_by_loans(client) -> dict:
    """{requirement key: (total required, [loan numbers])} across the client's open loans."""
    held = {}
    for loan in _open_loans(client):
        for req in requirements_for(loan.product, loan_amount_of(loan)):
            total, numbers = held.get(req.key, (Decimal('0'), []))
            held[req.key] = (total + req.amount, numbers + [loan.loan_number])
    return held


def check_withdrawal_lien(savings_account, amount: Decimal) -> None:
    """
    Refuse a withdrawal that would take the client's savings below what their
    open loans require. Loan repayments and loan fees are not withdrawals and
    don't come through here.
    """
    amount = Decimal(amount)
    for key, (required, numbers) in held_by_loans(savings_account.client).items():
        if not _counts(savings_account, key):
            continue
        balance = savings_balance(savings_account.client, key)
        if balance - amount < required:
            allowed = max(balance - required, Decimal('0.00'))
            raise ValidationError(
                f"This withdrawal would leave the client with less than the ₦{required:,.2f} "
                f"they must keep in savings while loan {', '.join(numbers)} is open. "
                f"Most that can be withdrawn now: ₦{allowed:,.2f}."
            )


# ── Report ───────────────────────────────────────────────────────────────────

def savings_shortfalls(loan_queryset) -> list[dict]:
    """Open loans in ``loan_queryset`` whose client holds less savings than required."""
    rows = []
    loans = (
        loan_queryset.filter(status__in=OPEN_LOAN_STATUSES)
        .select_related('client', 'branch', 'product__product')
    )
    for loan in loans:
        for req in requirements_for(loan.product, loan_amount_of(loan)):
            balance = savings_balance(loan.client, req.key)
            if balance < req.amount:
                rows.append({
                    'id': loan.pk,
                    'loan_number': loan.loan_number,
                    'client_id': loan.client_id,
                    'client_name': loan.client.full_name,
                    'branch_name': loan.branch.name if loan.branch_id else '',
                    'product_name': loan.product.product.name,
                    'status': loan.status,
                    'loan_amount': str(loan_amount_of(loan)),
                    'requirement': (
                        f"{req.label} (set on product)" if req.source == 'product'
                        else f"{default_percent():g}% of loan in savings (default)"
                    ),
                    'required': str(req.amount),
                    'savings_balance': str(balance),
                    'shortfall': str(req.amount - balance),
                })
    rows.sort(key=lambda r: Decimal(r['shortfall']), reverse=True)
    return rows
