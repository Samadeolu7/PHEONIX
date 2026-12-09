"""
Loans the client paid off in full that were left open.

Before record_payment() treated a payment of the whole balance as a payoff,
schedule drift could push principal below zero while interest/fees stayed
above it: the balances netted to zero but the loan stayed active, and the
daily job kept charging late penalties on it.

A loan is caught here when principal + interest + fees net to zero (or less)
while it is still active/disbursed/defaulted. Closing it:

  1. takes its last standing repayment (LNPMT) journal as the payoff;
  2. reverses every penalty accrual (LNPEN) posted after that payoff — the
     client owed nothing then. Client statements hide reversed entries and
     their reversals, so the client sees only what was really charged;
  3. if nothing beyond a TOLERANCE rounding residue is then owed, zeroes the
     balances, marks every open schedule row paid as of the payoff date and
     marks the loan paid_off with closed_date = payoff date.

Anything still owing after step 2 is refused (needs review).

Used by the close_paid_off_loans command and the Loan clean-up page.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction as db_transaction
from django.db.models import F, Q

OPEN_STATUSES = ('active', 'disbursed', 'defaulted')
TOLERANCE = Decimal('0.05')
REVERSAL_REASON = 'Penalty charged after the client had already paid the loan off in full.'


def candidates(queryset):
    """Open loans whose principal + interest + fees net to zero or less."""
    return (
        queryset.filter(status__in=OPEN_STATUSES, is_deleted=False)
        .annotate(_non_penalty=F('outstanding_principal') + F('outstanding_interest') + F('outstanding_fees'))
        .filter(_non_penalty__lte=TOLERANCE)
    )


def _net_debit_on(txn, account) -> Decimal:
    net = Decimal('0.00')
    for e in txn.entries.filter(account=account):
        net += e.amount if e.side == e.DEBIT else -e.amount
    return net


def plan(loan) -> dict:
    """
    What closing this loan would do. Writes nothing.

    {'eligible': bool, 'reason': str (when not eligible), 'payoff': Transaction|None,
     'late_penalties': [Transaction], 'late_penalty_total': Decimal, 'still_owed': Decimal}
    """
    from transactions.models import Transaction

    result = {'eligible': False, 'reason': '', 'payoff': None, 'late_penalties': [],
              'late_penalty_total': Decimal('0.00'), 'still_owed': Decimal('0.00')}

    if loan.status not in OPEN_STATUSES:
        result['reason'] = f'Loan is {loan.get_status_display()}, not open.'
        return result
    non_penalty = loan.outstanding_principal + loan.outstanding_interest + loan.outstanding_fees
    if non_penalty > TOLERANCE:
        result['reason'] = f'Principal, interest and fees still owing: ₦{non_penalty:,.2f}.'
        result['still_owed'] = non_penalty + loan.outstanding_penalties
        return result

    standing = Q(is_reversed=False, is_reversal=False)
    payoff = (
        Transaction.all_objects.filter(standing, series__code='LNPMT', entries__account=loan.account)
        .distinct().order_by('-date', '-created_at').first()
    )
    if payoff is None:
        result['reason'] = 'Nothing owed on principal, interest or fees, but no repayment was found.'
        return result
    result['payoff'] = payoff

    late = list(
        Transaction.all_objects.filter(
            standing, series__code='LNPEN', entries__account=loan.account,
            created_at__gt=payoff.created_at,
        ).distinct().order_by('date', 'created_at')
    )
    late_total = sum((_net_debit_on(t, loan.account) for t in late), Decimal('0.00'))
    still_owed = non_penalty + loan.outstanding_penalties - late_total
    result.update(late_penalties=late, late_penalty_total=late_total, still_owed=still_owed)

    if abs(still_owed) > TOLERANCE:
        result['reason'] = (
            f'₦{still_owed:,.2f} would still be owing after removing the penalties charged '
            f'after payoff. Check this loan by hand.'
        )
        return result
    result['eligible'] = True
    return result


def describe(loan, p=None) -> dict:
    """JSON-friendly row for the clean-up page."""
    p = p or plan(loan)
    return {
        'id': loan.pk,
        'loan_number': loan.loan_number,
        'client_id': loan.client_id,
        'client_name': loan.client.full_name,
        'branch_name': getattr(loan.branch, 'name', ''),
        'product_name': loan.product.product.name if loan.product_id else '',
        'status': loan.status,
        'outstanding_principal': str(loan.outstanding_principal),
        'outstanding_interest': str(loan.outstanding_interest),
        'outstanding_fees': str(loan.outstanding_fees),
        'outstanding_penalties': str(loan.outstanding_penalties),
        'paid_off_on': p['payoff'].date.isoformat() if p['payoff'] else None,
        'late_penalty_count': len(p['late_penalties']),
        'late_penalty_total': str(p['late_penalty_total']),
        'still_owed': str(p['still_owed']),
        'eligible': p['eligible'],
        'reason': p['reason'],
    }


@db_transaction.atomic
def close(loan, user=None) -> dict:
    """Close a paid-off loan left open. Raises ValidationError if it isn't one."""
    from common.models import FinancialAuditLog, log_financial_event
    from loans.models import LoanAccount

    loan = LoanAccount.all_objects.select_for_update().get(pk=loan.pk)
    p = plan(loan)
    if not p['eligible']:
        raise ValidationError(f"{loan.loan_number} was not closed: {p['reason']}")
    payoff = p['payoff']

    for txn in p['late_penalties']:
        txn.reverse(user, reason=REVERSAL_REASON)

    rows_closed = 0
    for row in loan.repayment_schedule.filter(status__in=['pending', 'partial', 'overdue']):
        row.status = 'paid'
        row.payment_date = payoff.date
        row.days_late = max(0, (payoff.date - row.due_date).days) if row.due_date else 0
        row.save(update_fields=['status', 'payment_date', 'days_late', 'updated_at'])
        rows_closed += 1

    before = {
        'outstanding_principal': str(loan.outstanding_principal),
        'outstanding_interest': str(loan.outstanding_interest),
        'outstanding_fees': str(loan.outstanding_fees),
        'outstanding_penalties': str(loan.outstanding_penalties),
        'status': loan.status,
    }
    loan.outstanding_principal = Decimal('0.00')
    loan.outstanding_interest = Decimal('0.00')
    loan.outstanding_fees = Decimal('0.00')
    loan.outstanding_penalties = Decimal('0.00')
    loan.arrears_amount = Decimal('0.00')
    loan.days_in_arrears = 0
    loan.installments_paid = loan.repayment_schedule.filter(status='paid').count()
    loan.status = 'paid_off'
    loan.closed_date = payoff.date
    loan.save(update_fields=[
        'outstanding_principal', 'outstanding_interest', 'outstanding_fees',
        'outstanding_penalties', 'arrears_amount', 'days_in_arrears',
        'installments_paid', 'status', 'closed_date', 'updated_at',
    ])

    log_financial_event(
        FinancialAuditLog.LOAN_BALANCE_CORRECTION,
        acted_by=user,
        record_type='LoanAccount',
        record_id=str(loan.pk),
        amount=-p['late_penalty_total'],
        description=(
            f'Closed paid-off loan {loan.loan_number}: paid in full on {payoff.date} but left '
            f'open; reversed {len(p["late_penalties"])} penalty charge(s) after payoff '
            f'({p["late_penalty_total"]:,.2f}), closed {rows_closed} schedule row(s).'
        ),
        extra={
            'loan_number': loan.loan_number,
            'payoff_journal': payoff.reference_number,
            'reversed_penalties': [t.reference_number for t in p['late_penalties']],
            'reversed_total': str(p['late_penalty_total']),
            'rows_closed': rows_closed,
            'before': before,
            'source': 'loans.payoff_cleanup',
        },
    )
    return {'loan_number': loan.loan_number, 'paid_off_on': payoff.date.isoformat(),
            'penalties_reversed': str(p['late_penalty_total']), 'rows_closed': rows_closed}
