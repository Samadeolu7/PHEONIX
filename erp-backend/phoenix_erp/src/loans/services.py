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


def check_savings_requirement(client, loan_product, requested_amount: Decimal) -> None:
    """
    Hard-block check: raise ValidationError if the client does not hold enough
    savings to satisfy any active requirement on the loan product.

    Args:
        client:           clients.Client instance.
        loan_product:     loans.LoanProduct instance.
        requested_amount: The loan amount being applied for.

    Raises:
        ValidationError: describing EVERY unsatisfied requirement, so the user
                         sees all failures at once rather than one at a time.
    """
    requirements = loan_product.savings_requirements.filter(is_active=True).select_related(
        'savings_product'
    )
    if not requirements.exists():
        return

    errors = []
    for req in requirements:
        current_balance = _client_savings_balance_for_product(client, req.savings_product)
        minimum_required = req.required_amount(requested_amount)

        if current_balance < minimum_required:
            shortfall = minimum_required - current_balance
            errors.append(
                f"Insufficient {req.savings_product.name} balance: "
                f"required ₦{minimum_required:,.2f}, "
                f"available ₦{current_balance:,.2f} "
                f"(short by ₦{shortfall:,.2f})."
            )

    if errors:
        raise ValidationError(errors)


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

    for fee in fee_lines:
        amount = fee.calculate(loan_amount)
        if amount <= Decimal('0.00'):
            continue

        # ── Resolve debit destination for this fee ───────────────────────
        fee_route = fee_routing.get(fee.pk) or {}
        destination = fee.debit_destination

        if destination == 'user_choice':
            # Take the user's explicit choice; default to cashier if not provided
            destination = fee_route.get('destination', 'cashier')

        # ── Resolve the debit account ────────────────────────────────────
        debit_account = None
        savings_record: Optional[SavingsAccount] = None

        if destination == 'savings':
            # Find the target savings account for this client
            savings_account_id = fee_route.get('savings_account_id')
            if savings_account_id:
                savings_record = (
                    SavingsAccount.objects
                    .filter(pk=savings_account_id, client=client,
                            status__in=_REQUIREMENT_COUNTABLE_STATUSES)
                    .select_related('account')
                    .first()
                )
            if not savings_record and fee.default_savings_product_id:
                # Fall back to the configured default savings product
                savings_record = (
                    SavingsAccount.objects
                    .filter(
                        client=client,
                        product__code=fee.default_savings_product.code,
                        product__product_type=fee.default_savings_product.product_type,
                        status__in=_REQUIREMENT_COUNTABLE_STATUSES,
                    )
                    .select_related('account')
                    .first()
                )
            if not savings_record:
                # Last resort: first active savings account for this client
                savings_record = (
                    SavingsAccount.objects
                    .filter(client=client, status__in=_REQUIREMENT_COUNTABLE_STATUSES)
                    .select_related('account')
                    .order_by('opened_on')
                    .first()
                )
            if not savings_record:
                raise ValidationError(
                    f"Fee '{fee.name}' is configured to debit savings, but client "
                    f"{client.full_name} has no active savings account."
                )
            available = savings_record.available_balance
            if available < amount:
                raise ValidationError(
                    f"Insufficient savings balance for fee '{fee.name}': "
                    f"required ₦{amount:,.2f}, available ₦{available:,.2f} "
                    f"in {savings_record.account_number}."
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
        app, created = LoanFeeApplication.objects.get_or_create(
            loan_account=loan_account,
            fee_config=fee,
            defaults={
                'calculated_amount': amount,
                'debit_destination_used': destination,
                'savings_account_debited': savings_record,
                'owner': loan_account.owner,
                'branch': loan_account.branch,
            },
        )
        if not created and app.posted:
            results.append(app)
            continue
        if not created:
            app.calculated_amount = amount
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
        app.posting_date = timezone.now().date()
        app.journal_entry = journal
        app.debit_destination_used = destination
        app.savings_account_debited = savings_record
        app.save(update_fields=['posted', 'posting_date', 'journal_entry', 'debit_destination_used', 'savings_account_debited', 'updated_at'])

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

    Approval and disbursement fees are posted after the loan action itself
    succeeds, and a failure there (e.g. no till for the staff member in the
    client's branch) only comes back as a warning — so the loan goes ahead
    without its fee. This lists those fees so staff can see and collect them.

    Only fee lines that existed when their trigger was reached are counted, so
    loans booked before a fee was configured are not flagged.
    """
    trigger_dates = _fee_trigger_dates(loan_account)
    posted_ids = set(
        loan_account.fee_applications.filter(posted=True).values_list('fee_config_id', flat=True)
    )
    loan_amount = loan_account.approved_amount or loan_account.requested_amount or Decimal('0')
    result = []
    for fee in loan_account.product.fee_lines.filter(is_active=True).order_by('order', 'name'):
        if fee.pk in posted_ids:
            continue
        reached_on = trigger_dates.get(fee.posting_trigger)
        if reached_on is None:
            continue
        if fee.created_at and fee.created_at.date() > reached_on:
            continue
        amount = fee.calculate(loan_amount)
        if amount <= Decimal('0.00'):
            continue
        result.append({
            'id': fee.pk,
            'name': fee.name,
            'amount': str(amount),
            'posting_trigger': fee.posting_trigger,
            'debit_destination': fee.debit_destination,
        })
    return result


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
