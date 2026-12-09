# loans/services.py
"""
Business logic for product-driven loan fee collection and savings requirements.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from django.db import transaction as db_transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from typing import Optional

from .models import LoanAccount, LoanProductFee, LoanFeeApplication, LoanProductSavingsRequirement

logger = logging.getLogger(__name__)


# Savings account statuses whose balance counts towards a loan's savings
# requirement. 'dormant' is included on purpose: the legacy importer marked
# every zero-balance account dormant and nothing flips it back on deposit, so
# clients who later saved up were seen as having ₦0 and blocked from loans.
_REQUIREMENT_COUNTABLE_STATUSES = ('active', 'dormant')


def _client_savings_balance_for_product(client, savings_product) -> Decimal:
    """
    Balance the client holds in the savings product a requirement points at.

    Products are cloned per branch (branches/services.py), so the same
    "Regular Savings" (SAV-REG) exists once per branch. The requirement's
    savings_product may be a different branch's copy from the one the client's
    account was opened on; match on product code + type so either copy counts
    (the client's own accounts are already confined to its tenant).
    """
    from savings.models import SavingsAccount

    qs = SavingsAccount.objects.filter(
        client=client,
        status__in=_REQUIREMENT_COUNTABLE_STATUSES,
    ).select_related('account')

    if savings_product.code:
        qs = qs.filter(
            product__code=savings_product.code,
            product__product_type=savings_product.product_type,
        )
    else:
        qs = qs.filter(product=savings_product)

    return sum((acct.current_balance for acct in qs), Decimal('0.00'))


def loan_product_for_branch(loan_product, branch):
    """
    Return ``branch``'s own copy of ``loan_product``.

    Loan products (and their GL accounts) are cloned per branch. A loan must be
    booked in the customer's branch, but the staff member keying it in picks
    from their own branch's product list — so swap in the customer branch's
    clone (matched by product code). Tenant-wide products (no branch) and
    products already in ``branch`` are returned unchanged.

    Raises ValidationError if the customer's branch has no copy of the product.
    """
    from .models import LoanProduct

    if branch is None or loan_product.branch_id in (None, branch.pk):
        return loan_product

    match = (
        LoanProduct.objects
        .filter(
            product__code=loan_product.product.code,
            product__product_type=loan_product.product.product_type,
            branch=branch,
            is_deleted=False,
        )
        .select_related('product', 'parent_account')
        .first()
    )
    if match is None:
        raise ValidationError(
            f"Loan product '{loan_product.product.name}' is not set up in the "
            f"client's branch ({branch.name}). Set it up there before booking "
            f"this loan."
        )
    return match


def remap_fee_routing(fee_routing: dict, from_product, to_product) -> dict:
    """
    fee_routing is keyed by LoanProductFee pk of the product the form showed.
    When the loan is booked on another branch's copy of the product, re-key it
    to that copy's fee lines (matched by fee name).
    """
    if not fee_routing or from_product.pk == to_product.pk:
        return fee_routing
    names = dict(from_product.fee_lines.values_list('pk', 'name'))
    target = dict(to_product.fee_lines.values_list('name', 'pk'))
    remapped = {}
    for fee_pk, route in fee_routing.items():
        new_pk = target.get(names.get(fee_pk))
        if new_pk is not None:
            remapped[new_pk] = route
    return remapped


def check_savings_requirement(client, loan_product, requested_amount: Decimal,
                              less: Decimal = Decimal('0')) -> None:
    """
    Hard-block check: raise ValidationError (one message per unmet rule) if
    the client doesn't hold the savings this loan product's own savings
    requirements call for (none set = none required). See
    loans/savings_requirement.py.
    """
    from .savings_requirement import check_savings_requirement as _check
    _check(client, loan_product, requested_amount, less=less)


def _posted_fee_ids(loan_account: LoanAccount) -> set:
    """Fee lines already posted on this loan (unscoped: older rows have no tenant)."""
    return set(
        LoanFeeApplication._base_manager
        .filter(loan_account=loan_account, posted=True, is_deleted=False)
        .values_list('fee_config_id', flat=True)
    )


def unposted_fee_total(loan_account: LoanAccount, trigger: str) -> Decimal:
    """Total of this loan's active fees for ``trigger`` that haven't been posted yet."""
    posted = _posted_fee_ids(loan_account)
    loan_amount = loan_account.approved_amount or loan_account.requested_amount or Decimal('0')
    total = Decimal('0')
    for fee in loan_account.product.fee_lines.filter(posting_trigger=trigger, is_active=True):
        if fee.pk not in posted:
            total += max(fee.calculate(loan_amount), Decimal('0'))
    if trigger == 'approval':
        total += sum((c[1] for c in product_upfront_charges(loan_account)), Decimal('0'))
    return total


def product_upfront_charges(loan_account: LoanAccount) -> list:
    """
    The loan product's own processing fee and insurance (the fields on the
    product form), for products with no fee lines — the same rule
    LoanAccount.approve() uses. Returns [(name, amount, income GL account)],
    empty once they've been collected for this loan.

    These used to be recorded only as outstanding_fees on the loan, which no
    repayment ever collects (schedules carry no fees), so they were never
    actually received. They are now taken from savings at approval.
    """
    product = loan_account.product
    if product.fee_lines.filter(is_active=True).exists():
        return []
    if _product_charges_journal(loan_account) is not None:
        return []
    amount = loan_account.approved_amount or loan_account.requested_amount or Decimal('0')
    out = []
    pf = Decimal(product.calculate_processing_fee(amount) or 0).quantize(Decimal('0.01'))
    if pf > 0:
        out.append(('Processing fee', pf, product.fee_income_account))
    ins = Decimal(product.calculate_insurance(amount) or 0).quantize(Decimal('0.01'))
    if ins > 0:
        out.append(('Insurance', ins, product.insurance_income_account))
    return out


def _product_charges_reference(loan_account) -> str:
    return f"LNCHG-{loan_account.loan_number}"


def _product_charges_journal(loan_account):
    from transactions.models import Transaction as JournalEntry
    return (
        JournalEntry._base_manager
        .filter(workflow_reference=_product_charges_reference(loan_account))
        .first()
    )


def _savings_with_room(client, amount: Decimal, used: dict):
    """Client's savings account that can cover ``amount`` after ``used`` (pk -> already earmarked)."""
    from savings.models import SavingsAccount

    accounts = sorted(
        SavingsAccount.objects.filter(client=client, status__in=_REQUIREMENT_COUNTABLE_STATUSES)
        .select_related('account'),
        key=lambda a: -_withdrawable(a),
    )
    for acct in accounts:
        if _withdrawable(acct) - used.get(acct.pk, Decimal('0')) >= amount:
            return acct
    return None


def check_product_charges_collectable(loan_account: LoanAccount) -> None:
    """Refuse approval if the product's processing fee/insurance can't be taken from savings."""
    charges = product_upfront_charges(loan_account)
    if not charges:
        return
    errors, used, total = [], {}, Decimal('0')
    for name, amount, gl in charges:
        total += amount
        if gl is None:
            errors.append(
                f"{name}: the loan product has no "
                f"{'fee income' if name == 'Processing fee' else 'insurance income'} account set"
            )
            continue
        acct = _savings_with_room(loan_account.client, amount, used)
        if acct is None:
            errors.append(f"{name} ₦{amount:,.2f}: not covered by savings")
        else:
            used[acct.pk] = used.get(acct.pk, Decimal('0')) + amount
    if errors:
        raise ValidationError(
            f"Can't collect this loan's charges (total ₦{total:,.2f}) from "
            f"{loan_account.client.full_name}'s savings: {'; '.join(errors)}. "
            "Deposit into the client's savings (or fix the product setup) first."
        )


def collect_product_charges(loan_account: LoanAccount, posted_by=None):
    """Take the product's processing fee/insurance from savings, in one journal entry."""
    from transactions.models import (
        Transaction as JournalEntry,
        TransactionEntry as JournalEntryLine,
        TransactionSeries,
    )
    from interbranch.services import add_entry

    charges = product_upfront_charges(loan_account)
    if not charges:
        return None
    check_product_charges_collectable(loan_account)
    series, _ = TransactionSeries.objects.get_or_create(
        code='LFAPR', defaults={'description': 'Loan Fees at Approval'},
    )
    journal = JournalEntry.objects.create(
        series=series,
        date=timezone.now().date(),
        description=(
            f"{' and '.join(c[0].lower() for c in charges).capitalize()} for loan "
            f"{loan_account.loan_number} ({loan_account.client.full_name})"
        ),
        workflow_reference=_product_charges_reference(loan_account),
        owner=loan_account.owner,
        branch=loan_account.branch,
        created_by=posted_by,
        tenant=loan_account.tenant,
    )
    used = {}
    for name, amount, gl in charges:
        acct = _savings_with_room(loan_account.client, amount, used)
        used[acct.pk] = used.get(acct.pk, Decimal('0')) + amount
        add_entry(journal, acct.account, JournalEntryLine.DEBIT, amount)
        JournalEntryLine.objects.create(
            transaction=journal, account=gl, side=JournalEntryLine.CREDIT, amount=amount,
        )
    journal.post()

    # Collected in cash terms now — not left owing on the loan.
    LoanAccount.objects.filter(pk=loan_account.pk).update(outstanding_fees=Decimal('0.00'))
    loan_account.outstanding_fees = Decimal('0.00')
    return journal


def create_loan_account_shell(client, product, user, branch, tenant):
    """
    Allocate a unique loan_number and auto-create the child GL (LOAN) account
    a new LoanAccount needs, under the product's parent_account — the same
    account-code-allocation algorithm LoanAccountViewSet.perform_create uses
    when a loan application is first submitted (loans/views.py).

    Returns (loan_number: str, gl_account: accounts.models.Account).
    Raises ValidationError if the product has no parent GL account configured
    or no GL account code is available.
    """
    import uuid
    from django.utils import timezone as tz
    from accounts.models import Account as GlAccount

    date_str = tz.localdate().strftime('%Y%m%d')
    loan_number = f"LN-{date_str}-{uuid.uuid4().hex[:6].upper()}"

    parent = product.parent_account
    if not parent:
        raise ValidationError('Loan product has no parent GL account configured.')

    scope_filter = {}
    if branch:
        scope_filter['branch'] = branch
    if tenant:
        scope_filter['tenant'] = tenant

    parent_int = int(parent.code)
    candidate_code = None
    for seq in range(1, 10000):
        candidate = str(parent_int + seq)
        if not GlAccount.objects.filter(**scope_filter, code=candidate).exists():
            candidate_code = candidate
            break
    if not candidate_code:
        raise ValidationError('No available GL account codes for this loan product.')

    gl_account = GlAccount.objects.create(
        code=candidate_code,
        name=f"{client.full_name} – {product.product.name}",
        account_type=GlAccount.LOAN,
        account_level=GlAccount.LEVEL_CHILD,
        parent=parent,
        allow_manual_entries=True,
        is_system_account=True,
        balance=Decimal('0.00'),
        owner=user,
        branch=branch,
        tenant=tenant,
    )
    return loan_number, gl_account


# Fees due at these triggers are always debited from the client's savings.
SAVINGS_ONLY_TRIGGERS = ('approval', 'disbursement')


def _withdrawable(savings_account) -> Decimal:
    """
    What can be taken from savings for loan fees: the real balance above the
    account's minimum. Overdraft is ignored — fees must never push savings
    negative.
    """
    return savings_account.current_balance - (savings_account.minimum_balance or Decimal('0'))


def _fee_savings_candidates(client, fee) -> list:
    """Client's usable savings accounts, fee's default product first, then largest balance."""
    from savings.models import SavingsAccount

    accounts = list(
        SavingsAccount.objects
        .filter(client=client, status__in=_REQUIREMENT_COUNTABLE_STATUSES)
        .select_related('account', 'product')
    )
    default = fee.default_savings_product

    def rank(acct):
        preferred = bool(
            default and acct.product.code == default.code
            and acct.product.product_type == default.product_type
        )
        return (0 if preferred else 1, -_withdrawable(acct))

    return sorted(accounts, key=rank)


def _savings_account_for_fee(client, fee, amount: Decimal, savings_account_id=None):
    """
    Pick the savings account to debit ``amount`` for ``fee``: the one asked
    for, else the fee's default savings product, else whichever account can
    cover it. Raises ValidationError when no account holds enough.
    """
    candidates = _fee_savings_candidates(client, fee)
    if savings_account_id:
        chosen = [a for a in candidates if str(a.pk) == str(savings_account_id)]
        candidates = chosen + [a for a in candidates if a not in chosen]
    if not candidates:
        raise ValidationError(
            f"Fee '{fee.name}' (₦{amount:,.2f}) is taken from savings, but "
            f"{client.full_name} has no active savings account."
        )
    for acct in candidates:
        if _withdrawable(acct) >= amount:
            return acct
    best = max(candidates, key=_withdrawable)
    raise ValidationError(
        f"Insufficient savings for fee '{fee.name}': needs ₦{amount:,.2f}, "
        f"{client.full_name}'s savings can cover ₦{max(_withdrawable(best), Decimal('0')):,.2f} "
        f"({best.account_number}). Deposit into savings first."
    )


def check_loan_fees_collectable(loan_account: LoanAccount, trigger: str) -> None:
    """
    Raise ValidationError (listing every problem) if the fees due at
    ``trigger`` can't be taken from the client's savings. Call before
    approving/disbursing so the action is refused rather than going ahead
    without its fees.
    """
    if trigger not in SAVINGS_ONLY_TRIGGERS:
        return
    if trigger == 'approval':
        check_product_charges_collectable(loan_account)
    posted = _posted_fee_ids(loan_account)
    loan_amount = loan_account.approved_amount or loan_account.requested_amount or Decimal('0')
    client = loan_account.client
    remaining = {}  # savings pk -> withdrawable left after earlier fees
    errors = []
    total = Decimal('0')
    for fee in loan_account.product.fee_lines.filter(
        posting_trigger=trigger, is_active=True,
    ).select_related('default_savings_product'):
        if fee.pk in posted:
            continue
        amount = fee.calculate(loan_amount)
        if amount <= 0:
            continue
        total += amount
        candidates = _fee_savings_candidates(client, fee)
        for acct in candidates:
            remaining.setdefault(acct.pk, _withdrawable(acct))
        pick = next((a for a in candidates if remaining[a.pk] >= amount), None)
        if pick is None:
            errors.append(f"{fee.name} ₦{amount:,.2f}")
        else:
            remaining[pick.pk] -= amount
    if errors:
        available = sum((max(v, Decimal('0')) for v in remaining.values()), Decimal('0'))
        raise ValidationError(
            f"{client.full_name}'s savings can't cover the {trigger} fees "
            f"(total ₦{total:,.2f}; savings available ₦{available:,.2f}). "
            f"Not covered: {', '.join(errors)}. Deposit into the client's savings first."
        )


@db_transaction.atomic
def apply_loan_fees(
    loan_account: LoanAccount,
    trigger: str,
    posted_by=None,
    cashier_account=None,
    fee_routing: Optional[dict] = None,
) -> list[LoanFeeApplication]:
    """
    Calculate and post all active fee lines for the given loan at the given trigger.

    Args:
        loan_account:   The LoanAccount being processed.
        trigger:        'registration', 'approval', or 'disbursement'.
        posted_by:      The User performing the action (journal entry created_by).
        cashier_account: The GL Account used when debit_destination='cashier'.
                         Required when any fee routes to cashier.
        fee_routing:    Per-fee override dict keyed by fee PK:
                        {
                          <fee_id>: {
                            'destination': 'cashier' | 'savings',
                            'savings_account_id': <int> | None,  # only when destination=savings
                          }
                        }
                        Used only for fees with debit_destination='user_choice'.

    Returns:
        List of LoanFeeApplication records that were created/updated.

    GL Entries:
        cashier mode:   Dr. Cashier/Cash account  /  Cr. Fee Income account
        savings mode:   Dr. Client Savings GL     /  Cr. Fee Income account
    """
    from transactions.models import (
        Transaction as JournalEntry,
        TransactionEntry as JournalEntryLine,
        TransactionSeries,
    )
    from savings.models import SavingsAccount

    fee_routing = fee_routing or {}

    fee_lines = loan_account.product.fee_lines.filter(
        posting_trigger=trigger,
        is_active=True,
    ).select_related('gl_income_account', 'default_savings_product')

    if not fee_lines.exists():
        return []

    loan_amount = loan_account.approved_amount or loan_account.requested_amount
    client = loan_account.client
    results = []

    series_code_map = {
        'registration': 'LFREG',
        'approval':     'LFAPR',
        'disbursement': 'LFDIS',
    }
    series_code = series_code_map.get(trigger, 'LFEE')
    series, _ = TransactionSeries.objects.get_or_create(
        code=series_code,
        defaults={'description': f'Loan Fees at {trigger.title()}'},
    )

    already_posted = {
        a.fee_config_id: a
        for a in LoanFeeApplication._base_manager.filter(
            loan_account=loan_account, posted=True, is_deleted=False,
        )
    }
    for fee in fee_lines:
        if fee.pk in already_posted:
            # Collected before — never charge it again.
            results.append(already_posted[fee.pk])
            continue
        full_amount = fee.calculate(loan_amount)
        partly = (
            LoanFeeApplication._base_manager
            .filter(loan_account=loan_account, fee_config=fee, is_deleted=False)
            .values_list('amount_collected', flat=True).first()
        ) or Decimal('0.00')
        amount = full_amount - partly
        if amount <= Decimal('0.00'):
            continue

        # ── Resolve debit destination for this fee ───────────────────────
        fee_route = fee_routing.get(fee.pk) or {}
        destination = fee.debit_destination

        if trigger in SAVINGS_ONLY_TRIGGERS:
            # Fees due at approval/disbursement are taken from the client's
            # savings: the approver/disburser isn't receiving cash at a till,
            # and a till lookup failing here used to let the loan go ahead
            # with its fees silently skipped (LN-20261126-2B9F99).
            destination = 'savings'
        elif destination == 'user_choice':
            # Take the user's explicit choice; default to cashier if not provided
            destination = fee_route.get('destination', 'cashier')

        # ── Resolve the debit account ────────────────────────────────────
        debit_account = None
        savings_record: Optional[SavingsAccount] = None

        if destination == 'savings':
            savings_record = _savings_account_for_fee(
                client, fee, amount, fee_route.get('savings_account_id'),
            )
            debit_account = savings_record.account
        else:
            # destination == 'cashier'
            if cashier_account is None:
                raise ValidationError(
                    f"Fee '{fee.name}' requires a cashier account but none was provided."
                )
            debit_account = cashier_account

        # ── Upsert the application record ────────────────────────────────
        # Unscoped lookup: older rows were saved with no tenant and are
        # invisible to the tenant-scoped default manager, which made this
        # create a second row and hit the unique (loan, fee) constraint.
        app, created = LoanFeeApplication._base_manager.get_or_create(
            loan_account=loan_account,
            fee_config=fee,
            defaults={
                'calculated_amount': full_amount,
                'debit_destination_used': destination,
                'savings_account_debited': savings_record,
                'owner': loan_account.owner,
                'branch': loan_account.branch,
                'tenant': loan_account.tenant,
            },
        )
        if not created and app.posted and not app.is_deleted:
            results.append(app)
            continue
        if not created and app.is_deleted:
            app.is_deleted = False
            app.posted = False
            app.save(update_fields=['is_deleted', 'posted', 'updated_at'])
        if not created:
            app.calculated_amount = full_amount
            app.debit_destination_used = destination
            app.savings_account_debited = savings_record
            app.save(update_fields=['calculated_amount', 'debit_destination_used', 'savings_account_debited', 'updated_at'])

        # ── GL journal entry ─────────────────────────────────────────────
        journal = JournalEntry.objects.create(
            series=series,
            date=timezone.now().date(),
            description=(
                f"{fee.name} for loan {loan_account.loan_number} "
                f"({loan_account.client.full_name})"
            ),
            owner=loan_account.owner,
            branch=loan_account.branch,
            created_by=posted_by,
        )

        # The bank/till may be in another branch than this entry; add_entry
        # routes it through Due To/Due From so both branches balance.
        from interbranch.services import add_entry
        add_entry(journal, debit_account, JournalEntryLine.DEBIT, amount)
        JournalEntryLine.objects.create(
            transaction=journal,
            account=fee.gl_income_account,
            side=JournalEntryLine.CREDIT,
            amount=amount,
        )

        journal.post()

        app.posted = True
        app.amount_collected = full_amount
        app.posting_date = timezone.now().date()
        app.journal_entry = journal
        app.debit_destination_used = destination
        app.savings_account_debited = savings_record
        app.save(update_fields=['posted', 'amount_collected', 'posting_date', 'journal_entry', 'debit_destination_used', 'savings_account_debited', 'updated_at'])

        results.append(app)

    return results


def _fee_trigger_dates(loan_account: LoanAccount) -> dict:
    """Date each fee trigger was reached for this loan (missing = not reached)."""
    dates = {}
    registered = loan_account.application_date or (
        loan_account.created_at.date() if loan_account.created_at else None
    )
    if registered:
        dates['registration'] = registered
    if loan_account.approval_date:
        dates['approval'] = loan_account.approval_date
    disbursed = loan_account.original_disbursement_date or loan_account.disbursement_date
    if disbursed:
        dates['disbursement'] = disbursed
    return dates


def uncollected_loan_fees(loan_account: LoanAccount) -> list[dict]:
    """
    Fee lines this loan should already have paid but that were never posted.

    Before approval/disbursement fees were posted in the same step as the
    loan action, a failure there (e.g. no till for the approver in the
    client's branch) only came back as a warning, so loans went ahead without
    their fees. This lists those fees so staff can see and collect them.

    Only fee lines that existed when their trigger was reached are counted, so
    loans booked before a fee was configured are not flagged. Uses .all() so a
    caller can prefetch ``fee_applications`` and ``product__fee_lines``.
    """
    if loan_account.status in ('rejected', 'cancelled'):
        return []
    trigger_dates = _fee_trigger_dates(loan_account)
    if 'fee_applications' in getattr(loan_account, '_prefetched_objects_cache', {}):
        apps = [a for a in loan_account.fee_applications.all() if not a.is_deleted]
    else:
        apps = list(LoanFeeApplication._base_manager.filter(loan_account=loan_account, is_deleted=False))
    posted_ids = {a.fee_config_id for a in apps if a.posted}
    collected = {a.fee_config_id: a.amount_collected for a in apps if not a.posted}
    loan_amount = loan_account.approved_amount or loan_account.requested_amount or Decimal('0')
    fees = sorted(
        (f for f in loan_account.product.fee_lines.all() if f.is_active),
        key=lambda f: (f.order, f.name),
    )
    result = []
    for fee in fees:
        if fee.pk in posted_ids:
            continue
        reached_on = trigger_dates.get(fee.posting_trigger)
        if reached_on is None:
            continue
        if fee.created_at and fee.created_at.date() > reached_on:
            continue
        full_amount = fee.calculate(loan_amount)
        amount = full_amount - collected.get(fee.pk, Decimal('0.00'))
        if amount <= Decimal('0.00'):
            continue
        result.append({
            'id': fee.pk,
            'name': fee.name,
            'amount': str(amount),
            'full_amount': str(full_amount),
            'posting_trigger': fee.posting_trigger,
            'debit_destination': (
                'savings' if fee.posting_trigger in SAVINGS_ONLY_TRIGGERS else fee.debit_destination
            ),
        })
    return result


FEE_RECOVERY_SERIES = 'LFREC'


def _post_fee_from_savings(loan, fee, savings_account, amount: Decimal, full_amount: Decimal, posted_by=None):
    """Debit ``amount`` of ``fee`` from ``savings_account`` and record it on the loan's fee record."""
    from transactions.models import (
        Transaction as JournalEntry,
        TransactionEntry as JournalEntryLine,
        TransactionSeries,
    )
    from interbranch.services import add_entry

    series, _ = TransactionSeries.objects.get_or_create(
        code=FEE_RECOVERY_SERIES, defaults={'description': 'Loan Fees Collected from Savings'},
    )
    journal = JournalEntry.objects.create(
        series=series,
        date=timezone.now().date(),
        description=f"{fee.name} for loan {loan.loan_number} ({loan.client.full_name})",
        owner=loan.owner,
        branch=loan.branch,
        created_by=posted_by,
        tenant=loan.tenant,
    )
    add_entry(journal, savings_account.account, JournalEntryLine.DEBIT, amount)
    JournalEntryLine.objects.create(
        transaction=journal, account=fee.gl_income_account,
        side=JournalEntryLine.CREDIT, amount=amount,
    )
    journal.post()

    app, _ = LoanFeeApplication._base_manager.get_or_create(
        loan_account=loan, fee_config=fee,
        defaults={
            'calculated_amount': full_amount, 'owner': loan.owner,
            'branch': loan.branch, 'tenant': loan.tenant,
        },
    )
    app.is_deleted = False
    app.calculated_amount = full_amount
    app.amount_collected = (app.amount_collected or Decimal('0.00')) + amount
    app.posted = app.amount_collected >= full_amount
    app.posting_date = timezone.now().date()
    app.journal_entry = journal
    app.debit_destination_used = 'savings'
    app.savings_account_debited = savings_account
    app.save(update_fields=[
        'is_deleted', 'calculated_amount', 'amount_collected', 'posted', 'posting_date',
        'journal_entry', 'debit_destination_used', 'savings_account_debited', 'updated_at',
    ])
    return app


@db_transaction.atomic
def recover_fees_from_savings(client, posted_by=None, savings_account=None,
                              loans=None, triggers=None) -> dict:
    """
    Take a client's uncollected loan fees from their savings, as much as the
    savings allows: part of a fee if that's all there is, never below the
    account's minimum balance and never negative. Whatever is left is taken
    the next time savings is deposited (SavingsAccount.deposit calls this).

    savings_account: only this account (a deposit); else all the client's
                     usable savings, largest balance first.
    loans:           only these loans; else all the client's loans.
    triggers:        only fees due at these triggers.

    Returns {'collected': Decimal, 'remaining': Decimal}.
    """
    from savings.models import SavingsAccount

    if loans is None:
        loans = list(
            LoanAccount.objects.filter(client=client)
            .exclude(status__in=('rejected', 'cancelled'))
            .select_related('product', 'client')
            .order_by('application_date', 'pk')
        )
    if savings_account is not None:
        accounts = [savings_account]
    else:
        accounts = sorted(
            SavingsAccount.objects.filter(client=client, status__in=_REQUIREMENT_COUNTABLE_STATUSES)
            .select_related('account'),
            key=lambda a: -_withdrawable(a),
        )

    collected = Decimal('0.00')
    remaining = Decimal('0.00')
    for loan in loans:
        for item in uncollected_loan_fees(loan):
            if triggers and item['posting_trigger'] not in triggers:
                continue
            owed = Decimal(item['amount'])
            fee = LoanProductFee._base_manager.select_related('gl_income_account').get(pk=item['id'])
            for acct in accounts:
                if owed <= 0:
                    break
                acct.account.refresh_from_db(fields=['balance'])
                take = min(owed, max(_withdrawable(acct), Decimal('0.00')))
                if take <= 0:
                    continue
                _post_fee_from_savings(loan, fee, acct, take, Decimal(item['full_amount']), posted_by)
                owed -= take
                collected += take
            remaining += owed
    return {'collected': collected, 'remaining': remaining}


def loans_with_uncollected_fees(queryset) -> list[dict]:
    """Every loan in ``queryset`` with uncollected fees, with the client's usable savings."""
    from django.db.models import Prefetch
    from savings.models import SavingsAccount

    loans = list(
        queryset
        .filter(product__fee_lines__is_active=True)
        .exclude(status__in=('rejected', 'cancelled'))
        .distinct()
        .select_related('client', 'branch', 'product__product')
        .prefetch_related(
            Prefetch('fee_applications', queryset=LoanFeeApplication._base_manager.all()),
            'product__fee_lines',
        )
    )
    rows = []
    for loan in loans:
        fees = uncollected_loan_fees(loan)
        if fees:
            rows.append((loan, fees))
    if not rows:
        return []

    savings_by_client = {}
    for acct in (
        SavingsAccount.objects
        .filter(client_id__in={loan.client_id for loan, _ in rows},
                status__in=_REQUIREMENT_COUNTABLE_STATUSES)
        .select_related('account')
    ):
        savings_by_client[acct.client_id] = (
            savings_by_client.get(acct.client_id, Decimal('0')) + max(_withdrawable(acct), Decimal('0'))
        )

    out = []
    for loan, fees in rows:
        total = sum((Decimal(f['amount']) for f in fees), Decimal('0'))
        out.append({
            'id': loan.pk,
            'loan_number': loan.loan_number,
            'client_id': loan.client_id,
            'client_name': loan.client.full_name,
            'branch_name': loan.branch.name if loan.branch_id else '',
            'product_name': loan.product.product.name,
            'status': loan.status,
            'disbursement_date': loan.disbursement_date,
            'fees': fees,
            'total': str(total),
            'savings_available': str(savings_by_client.get(loan.client_id, Decimal('0'))),
        })
    out.sort(key=lambda r: (r['disbursement_date'] is None, r['disbursement_date']), reverse=True)
    return out


class DisbursementService:
    """Encapsulates the disbursement approval/rejection/execution workflow."""

    @staticmethod
    @db_transaction.atomic
    def approve(disbursement, approved_by_user):
        """
        Approve a pending disbursement request.

        Raises ValidationError if the disbursement is not in pending_approval state
        or if the approver is the same user who requested it (maker-checker).
        """
        if disbursement.status != 'pending_approval':
            raise ValidationError("Only pending disbursements can be approved.")
        if disbursement.requested_by_id == approved_by_user.pk:
            raise ValidationError("The requester cannot approve their own disbursement.")

        disbursement.status = 'approved'
        disbursement.approved_by = approved_by_user
        from django.utils import timezone as tz
        disbursement.approved_at = tz.now()
        disbursement.save(update_fields=['status', 'approved_by', 'approved_at'])

        # Proactive alert: this is now waiting for a third, distinct person
        # to execute it (execute_disbursement() enforces executor != approver
        # != requester) — the only alert before this was the post-hoc
        # "already disbursed" one in execute(), too late to prompt anyone
        # into actually logging in and doing it.
        try:
            from notifications.telegram_alerts import notify_pending_disbursements
            loan = disbursement.loan
            notify_pending_disbursements(
                'loan_disbursement_awaiting_execution',
                f'⏳ Loan Disbursement Awaiting Execution — {loan.loan_number}',
                (
                    f"₦{loan.principal_amount:,.2f} approved for disbursement to {loan.client} "
                    f"by {approved_by_user.get_full_name() or approved_by_user.username} — "
                    f"needs a different, authorised person to execute it."
                ),
                owner=loan.owner, branch=loan.branch, related_object=disbursement,
            )
        except Exception:
            logger.exception(
                "Failed to send loan-disbursement-awaiting-execution Telegram alert for %s",
                disbursement.loan.loan_number,
            )

        return disbursement

    @staticmethod
    @db_transaction.atomic
    def reject(disbursement, rejected_by_user, reason: str):
        """Reject a pending or approved (not yet executed) disbursement request with a mandatory reason."""
        if disbursement.status not in ('pending_approval', 'approved'):
            raise ValidationError("Only pending or approved disbursements can be rejected.")
        if not reason or not reason.strip():
            raise ValidationError("A rejection reason is required.")

        disbursement.status = 'rejected'
        disbursement.approved_by = rejected_by_user
        disbursement.rejection_reason = reason.strip()
        from django.utils import timezone as tz
        disbursement.approved_at = tz.now()
        disbursement.save(update_fields=['status', 'approved_by', 'approved_at', 'rejection_reason'])
        return disbursement

    @staticmethod
    @db_transaction.atomic
    def execute(disbursement, bank_account_id: int, disbursed_by_user, notes: str = '',
                acknowledge_impact: bool = False, liquidity_note: str = ''):
        """
        Execute an approved disbursement.

        Resolves the BankAccount → GL Account, updates the disbursement notes,
        and delegates the actual disbursal + GL posting to
        LoanDisbursement.execute_disbursement().

        Args:
            disbursement:     LoanDisbursement instance (must be in 'approved' status).
            bank_account_id:  PK of the BankAccount to disburse from.
            disbursed_by_user: The User executing the disbursement.
            notes:            Optional free-text notes to attach to the record.

        Returns:
            The updated LoanDisbursement instance.

        Raises:
            ValidationError: if status is wrong, bank account is missing, or has
                             no linked GL account.
        """
        if disbursement.status != 'approved':
            raise ValidationError("Only approved disbursements can be executed.")

        from banks.models import BankAccount
        try:
            bank_account = BankAccount.objects.select_related('gl_account').get(
                pk=bank_account_id
            )
        except BankAccount.DoesNotExist:
            raise ValidationError("Bank account not found.")

        if not bank_account.gl_account_id:
            raise ValidationError(
                f"Bank account '{bank_account}' has no linked GL account. "
                "Please link a GL account to this bank account first."
            )

        gl_account = bank_account.gl_account

        # Liquidity gate (treasury app): a loan approved under a director override, or one the branch
        # can no longer afford, must be disbursed by a different director who acknowledges the impact.
        # The branch lock is held until this transaction ends, so the cash can't be double-spent.
        from treasury.services import gate as liquidity_gate
        _loan = disbursement.loan
        with liquidity_gate.branch_liquidity_lock(_loan.branch):
            try:
                with db_transaction.atomic():  # savepoint: a DB error in the gate can't poison this transaction
                    liquidity_gate.enforce_disbursement(
                        _loan, disbursed_by_user,
                        acknowledge_impact=acknowledge_impact, note=liquidity_note,
                    )
            except liquidity_gate.LiquidityBlocked:
                raise
            except Exception:
                # A bug in the forecast must not stop all disbursements; log loudly and let it through.
                logger.exception("Liquidity gate failed for loan %s; allowing disbursement", _loan.loan_number)

        if notes:
            disbursement.notes = notes
            disbursement.save(update_fields=['notes'])

        # execute_disbursement now receives the GL Account directly; disburse()
        # also has a fallback isinstance check as defence-in-depth.
        disbursement.execute_disbursement(
            disbursed_by_user=disbursed_by_user,
            disbursement_account=gl_account,
        )

        try:
            from notifications.telegram_alerts import notify_directors
            loan = disbursement.loan
            notify_directors(
                'loan_disbursed',
                f'💸 Loan Disbursed — {loan.loan_number}',
                (
                    f"₦{loan.disbursed_amount:,.2f} disbursed to {loan.client} from "
                    f"{bank_account} by {disbursed_by_user.get_full_name() or disbursed_by_user.username}."
                ),
                owner=loan.owner, branch=loan.branch, related_object=loan,
            )
        except Exception:
            logger.exception("Failed to send loan-disbursed Telegram alert for disbursement %s", disbursement.pk)

        return disbursement


def get_fee_preview(loan_product, loan_amount: Decimal) -> list[dict]:
    """
    Return a list of fee line previews for display in the loan application form.
    Does NOT write anything to the database.

    Returns:
        [
          {
            'id': int,
            'name': str,
            'fee_type': str,
            'calculated_amount': Decimal,
            'posting_trigger': str,
            'debit_destination': str,
            'default_savings_product_id': int | None,
            'default_savings_product_name': str | None,
          },
          ...
        ]
    """
    return [
        {
            'id': fee.pk,
            'name': fee.name,
            'fee_type': fee.fee_type,
            'calculated_amount': fee.calculate(loan_amount),
            'posting_trigger': fee.posting_trigger,
            'debit_destination': fee.debit_destination,
            'default_savings_product_id': fee.default_savings_product_id,
            'default_savings_product_name': (
                fee.default_savings_product.name if fee.default_savings_product else None
            ),
        }
        for fee in loan_product.fee_lines.filter(is_active=True).order_by('order', 'name')
    ]


# Journal series fees for a loan are posted under (apply_loan_fees,
# collect_product_charges, _post_fee_from_savings).
LOAN_FEE_SERIES = ('LFREG', 'LFAPR', 'LFDIS', 'LFEE', FEE_RECOVERY_SERIES)


def _loan_fee_journals(loan_account: LoanAccount) -> list:
    """Every standing (not reversed) journal that charged a fee for this loan."""
    from django.db.models import Q
    from transactions.models import Transaction as JournalEntry

    app_journal_ids = (
        LoanFeeApplication._base_manager
        .filter(loan_account=loan_account, journal_entry__isnull=False)
        .values_list('journal_entry_id', flat=True)
    )
    return list(
        JournalEntry._base_manager.filter(
            Q(pk__in=list(app_journal_ids))
            | Q(workflow_reference=_product_charges_reference(loan_account))
            | Q(series__code__in=LOAN_FEE_SERIES,
                description__contains=f"for loan {loan_account.loan_number} ("),
            is_reversed=False, is_reversal=False, is_deleted=False,
            interbranch_parent__isnull=True,
        ).distinct().order_by('date', 'created_at')
    )


def _savings_debit_account(journal):
    """The client savings GL account a fee journal debited (main entry or inter-branch leg), if any."""
    from savings.models import SavingsAccount
    from transactions.models import TransactionEntry as JournalEntryLine

    entries = list(journal.entries.filter(side=JournalEntryLine.DEBIT).select_related('account'))
    for leg in journal.interbranch_legs.all():
        entries += list(leg.entries.filter(side=JournalEntryLine.DEBIT).select_related('account'))
    for entry in entries:
        if SavingsAccount._base_manager.filter(account_id=entry.account_id).exists():
            return entry.account
    return None


def _refundable_lines(loan_account: LoanAccount, journal) -> list:
    """
    [(name, amount, income GL account, refundable, fee_config_id)] for each fee
    a fee journal charged, read from its income (credit) lines.
    """
    from transactions.models import TransactionEntry as JournalEntryLine

    credits = list(journal.entries.filter(side=JournalEntryLine.CREDIT).order_by('pk').select_related('account'))
    product = loan_account.product

    if journal.workflow_reference == _product_charges_reference(loan_account):
        # collect_product_charges(): processing fee line first, then insurance.
        lines = []
        for idx, entry in enumerate(credits):
            if entry.account_id == product.insurance_income_account_id != product.fee_income_account_id:
                is_insurance = True
            elif entry.account_id == product.fee_income_account_id != product.insurance_income_account_id:
                is_insurance = False
            else:
                is_insurance = idx > 0
            if is_insurance:
                lines.append(('Insurance', entry.amount, entry.account, product.insurance_refundable, None))
            else:
                lines.append(('Processing fee', entry.amount, entry.account, product.processing_fee_refundable, None))
        return lines

    # Fee-line journals charge one fee each ("<fee name> for loan <number> (...)").
    fee = None
    app = (LoanFeeApplication._base_manager
           .filter(loan_account=loan_account, journal_entry=journal).select_related('fee_config').first())
    if app is not None:
        fee = app.fee_config
    else:
        for candidate in product.fee_lines.all():
            if journal.description.startswith(f"{candidate.name} for loan {loan_account.loan_number} ("):
                fee = candidate
                break
    name = fee.name if fee else journal.description
    refundable = fee.is_refundable if fee else True
    return [(name, e.amount, e.account, refundable, fee.pk if fee else None) for e in credits]


def refund_loan_fees(loan_account: LoanAccount, user=None, reason: str = '', dry_run: bool = False) -> dict:
    """
    Give back the refundable fees taken for a loan that will never be
    disbursed (rejected or cancelled before payout).

    Which fees are refundable is set on the loan product: each fee line's
    ``is_refundable``, and the product's own ``processing_fee_refundable`` /
    ``insurance_refundable``. Non-refundable fees are kept.

    Fees taken from the client's savings go back to that savings account:
    a fee journal that is wholly refundable is reversed (Transaction.reverse()),
    which client statements hide, so the client sees no charge at all; one
    that mixes refundable and non-refundable charges (the product's processing
    fee + insurance) gets a refund entry for the refundable part only.
    Fees paid in cash at a till are NOT refunded here: a cashier in the
    client's branch has to hand the cash back (cash custody rule), so they are
    returned in ``cash_fees``.

    With ``dry_run`` nothing is posted: the result says what would happen.

    Returns {'refunded': [(name, amount)], 'refunded_total': Decimal,
             'cash_fees': [(name, amount)], 'kept': [(name, amount)]}.
    """
    from transactions.models import (
        Transaction as JournalEntry,
        TransactionEntry as JournalEntryLine,
        TransactionSeries,
    )
    from interbranch.services import add_entry

    refunded, cash_fees, kept = [], [], []
    refunded_fee_ids = set()
    total = Decimal('0.00')
    reason = (reason or f"Loan {loan_account.loan_number} was not disbursed — fee refunded")[:255]

    for journal in _loan_fee_journals(loan_account):
        lines = _refundable_lines(loan_account, journal)
        to_refund = [l for l in lines if l[3] and l[1] > 0]
        kept += [(l[0], l[1]) for l in lines if not l[3]]
        if not to_refund:
            continue

        savings_gl = _savings_debit_account(journal)
        if savings_gl is None:
            cash_fees += [(l[0], l[1]) for l in to_refund]
            continue

        refund_ref = f"LFRFD-{journal.pk}"
        if JournalEntry._base_manager.filter(
            workflow_reference=refund_ref, is_reversed=False, is_deleted=False,
        ).exists():
            continue  # its refundable part was already refunded

        amount = sum((l[1] for l in to_refund), Decimal('0.00'))
        if dry_run:
            pass
        elif len(to_refund) == len(lines):
            journal.reverse(user, reason=reason)
        else:
            series, _ = TransactionSeries.objects.get_or_create(
                code='LFRFD', defaults={'description': 'Loan Fee Refunds'},
            )
            refund = JournalEntry.objects.create(
                series=series,
                date=timezone.now().date(),
                description=(
                    f"Refund of {' and '.join(l[0].lower() for l in to_refund)} — loan "
                    f"{loan_account.loan_number} not disbursed"
                )[:255],
                workflow_reference=refund_ref,
                owner=loan_account.owner,
                branch=loan_account.branch,
                created_by=user,
                tenant=loan_account.tenant,
            )
            for name, amt, gl, _r, _f in to_refund:
                JournalEntryLine.objects.create(
                    transaction=refund, account=gl, side=JournalEntryLine.DEBIT, amount=amt,
                )
            add_entry(refund, savings_gl, JournalEntryLine.CREDIT, amount)
            refund.post()

        refunded += [(l[0], l[1]) for l in to_refund]
        refunded_fee_ids |= {l[4] for l in to_refund if l[4]}
        total += amount

    if refunded_fee_ids and not dry_run:
        # Those fees are no longer charged for this loan.
        LoanFeeApplication._base_manager.filter(
            loan_account=loan_account, fee_config_id__in=refunded_fee_ids,
        ).update(posted=False, amount_collected=Decimal('0.00'), is_deleted=True)

    return {'refunded': refunded, 'refunded_total': total, 'cash_fees': cash_fees, 'kept': kept}
