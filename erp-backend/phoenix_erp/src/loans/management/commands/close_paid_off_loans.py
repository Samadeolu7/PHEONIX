"""
Management command: close_paid_off_loans

Finds loans the client has paid off that were left open, and closes them.

Until the fix in LoanAccount.record_payment(), a payment of the full balance
did not always close the loan: when the repayment schedule didn't add up to
the loan's own outstanding interest/fees (schedule drift), the payment pushed
the difference into principal, so principal went below zero while interest or
fees stayed above it. The balances netted to zero but the loan was only closed
when principal was *exactly* zero, so it stayed 'active' — and the daily job
then kept charging late penalties on installments the client had settled.

A loan is caught here when its principal + interest + fees net to zero (or
less) while it is still active/disbursed/defaulted. For each one:

  1. The payoff is its last standing repayment (LNPMT) journal.
  2. Every penalty accrual (LNPEN) posted on the loan *after* that payoff is
     reversed through Transaction.reverse() — the client owed nothing then.
     Client-facing statements hide reversed entries and their reversals, so
     the client sees only what was really charged and paid.
  3. If nothing (beyond a TOLERANCE rounding residue) is then owed, the
     outstanding balances are set to zero, every open schedule row is marked
     paid as of the payoff date, and the loan is marked paid_off with
     closed_date = payoff date.
  4. Anything still owing after step 2 is left alone and listed for review.

SAFETY:
  - Dry-run by default. Nothing is written until --apply.
  - Each loan is processed in its own savepoint.

Usage:
    python manage.py close_paid_off_loans                     # dry-run, whole book
    python manage.py close_paid_off_loans --loan LN-123       # dry-run, one loan
    python manage.py close_paid_off_loans --loan LN-123 --apply
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction as db_transaction
from django.db.models import Q

OPEN_STATUSES = ('active', 'disbursed', 'defaulted')
TOLERANCE = Decimal('0.05')
REVERSAL_REASON = (
    'Penalty charged after the client had already paid the loan off in full — '
    'see close_paid_off_loans.'
)


def _net_debit_on(txn, account) -> Decimal:
    net = Decimal('0.00')
    for e in txn.entries.filter(account=account):
        net += e.amount if e.side == e.DEBIT else -e.amount
    return net


class Command(BaseCommand):
    help = 'Close loans that were paid off in full but left open (and reverse penalties charged after payoff).'

    def add_arguments(self, parser):
        parser.add_argument('--loan', dest='loan_number', default=None,
                            help='Only check this loan_number.')
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes. Without this, only previews.')

    def handle(self, *args, **options):
        from loans.models import LoanAccount

        qs = LoanAccount.all_objects.filter(status__in=OPEN_STATUSES, is_deleted=False)
        if options['loan_number']:
            qs = qs.filter(loan_number=options['loan_number'])

        counts = {'applied': 0, 'dry_run_ok': 0, 'needs_review': 0}
        for loan_id in qs.order_by('loan_number').values_list('pk', flat=True):
            result = self._process(loan_id, options['apply'])
            if result in counts:
                counts[result] += 1

        self.stdout.write('')
        label = 'Done.' if options['apply'] else 'DRY-RUN done.'
        self.stdout.write(self.style.SUCCESS(
            f"{label} closed={counts['applied']} would_close={counts['dry_run_ok']} "
            f"needs_review={counts['needs_review']}"
        ))

    def _process(self, loan_id, apply_changes):
        from common.models import FinancialAuditLog, log_financial_event
        from loans.models import LoanAccount
        from transactions.models import Transaction

        with db_transaction.atomic():
            sid = db_transaction.savepoint()
            loan = LoanAccount.all_objects.select_for_update().get(pk=loan_id)

            non_penalty = loan.outstanding_principal + loan.outstanding_interest + loan.outstanding_fees
            if non_penalty > TOLERANCE:
                db_transaction.savepoint_rollback(sid)
                return 'unaffected'

            standing = Q(is_reversed=False, is_reversal=False)
            payoff = (
                Transaction.all_objects.filter(standing, series__code='LNPMT', entries__account=loan.account)
                .distinct().order_by('-date', '-created_at').first()
            )
            if payoff is None:
                db_transaction.savepoint_rollback(sid)
                self.stdout.write(self.style.WARNING(
                    f'[{loan.loan_number}] needs review — nothing owed on principal/interest/fees '
                    f'but no repayment found.'
                ))
                return 'needs_review'

            late_penalties = list(
                Transaction.all_objects.filter(
                    standing, series__code='LNPEN', entries__account=loan.account,
                    created_at__gt=payoff.created_at,
                ).distinct().order_by('date', 'created_at')
            )
            late_total = sum((_net_debit_on(t, loan.account) for t in late_penalties), Decimal('0.00'))
            penalties_after = loan.outstanding_penalties - late_total
            still_owed = non_penalty + penalties_after

            self.stdout.write(
                f'[{loan.loan_number}] {loan.client} status={loan.status} paid off {payoff.date} '
                f'({payoff.reference_number}); principal={loan.outstanding_principal:,.2f} '
                f'interest={loan.outstanding_interest:,.2f} fees={loan.outstanding_fees:,.2f} '
                f'penalty={loan.outstanding_penalties:,.2f}; '
                f'{len(late_penalties)} penalty charge(s) after payoff = {late_total:,.2f}'
            )

            if abs(still_owed) > TOLERANCE:
                db_transaction.savepoint_rollback(sid)
                self.stdout.write(self.style.WARNING(
                    f'    needs review — {still_owed:,.2f} would still be owing after removing '
                    f'post-payoff penalties. Not closed.'
                ))
                return 'needs_review'

            if not apply_changes:
                db_transaction.savepoint_rollback(sid)
                return 'dry_run_ok'

            for txn in late_penalties:
                txn.reverse(user=None, reason=REVERSAL_REASON)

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
                acted_by=None,
                record_type='LoanAccount',
                record_id=str(loan.pk),
                amount=-late_total,
                description=(
                    f'Closed paid-off loan {loan.loan_number}: paid in full on {payoff.date} but left '
                    f'open; reversed {len(late_penalties)} penalty charge(s) after payoff '
                    f'({late_total:,.2f}), closed {rows_closed} schedule row(s).'
                ),
                extra={
                    'loan_number': loan.loan_number,
                    'payoff_journal': payoff.reference_number,
                    'reversed_penalties': [t.reference_number for t in late_penalties],
                    'reversed_total': str(late_total),
                    'rows_closed': rows_closed,
                    'before': before,
                    'source_command': 'close_paid_off_loans',
                },
            )

            db_transaction.savepoint_commit(sid)
            self.stdout.write(self.style.SUCCESS(f'    closed.'))
            return 'applied'
