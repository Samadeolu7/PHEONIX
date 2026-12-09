"""
Management command: refund_rejected_loan_fees

Gives back the fees taken for loans that were rejected or cancelled before
being paid out.

Until loan rejection started refunding them (loans.services.refund_loan_fees),
rejecting an already-approved loan kept the processing fee/insurance and any
other fees taken from the client's savings. When the client applied again the
new loan charged them a second time.

For each rejected/cancelled loan that never disbursed, every refundable fee
(as set on the loan product) taken from the client's savings is put back in
that savings account; non-refundable fees are kept and listed. Client statements hide reversed entries, so the client sees
no charge for the rejected loan. Fees paid in cash at a till are only listed:
a cashier in the client's branch has to hand that cash back.

SAFETY:
  - Dry-run by default. Nothing is written until --apply.
  - Each loan is processed in its own savepoint.

Usage:
    python manage.py refund_rejected_loan_fees                    # dry-run, all
    python manage.py refund_rejected_loan_fees --loan LN-123      # dry-run, one
    python manage.py refund_rejected_loan_fees --loan LN-123 --apply
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction as db_transaction


class Command(BaseCommand):
    help = 'Refund fees taken from savings for loans rejected/cancelled before disbursement.'

    def add_arguments(self, parser):
        parser.add_argument('--loan', dest='loan_number', default=None,
                            help='Only this loan_number.')
        parser.add_argument('--apply', action='store_true',
                            help='Write the refunds. Without this, only previews.')

    def handle(self, *args, **options):
        from loans.models import LoanAccount
        from loans.services import refund_loan_fees

        qs = LoanAccount.all_objects.filter(
            status__in=('rejected', 'cancelled'), disbursement_date__isnull=True, is_deleted=False,
        )
        if options['loan_number']:
            qs = qs.filter(loan_number=options['loan_number'])

        apply_changes = options['apply']
        loans_hit, total = 0, Decimal('0.00')
        for loan in qs.order_by('loan_number'):
            with db_transaction.atomic():
                sid = db_transaction.savepoint()
                result = refund_loan_fees(
                    loan, None, reason=f"Loan {loan.loan_number} was {loan.status} — fees refunded",
                )
                if not result['refunded'] and not result['cash_fees'] and not result['kept']:
                    db_transaction.savepoint_rollback(sid)
                    continue
                loans_hit += 1
                total += result['refunded_total']
                self.stdout.write(f'[{loan.loan_number}] {loan.client} ({loan.status})')
                for desc, amount in result['refunded']:
                    self.stdout.write(f'    refund to savings {amount:,.2f}  {desc}')
                for desc, amount in result['kept']:
                    self.stdout.write(f'    kept (non-refundable) {amount:,.2f}  {desc}')
                for desc, amount in result['cash_fees']:
                    self.stdout.write(self.style.WARNING(
                        f'    paid in cash — refund at the till {amount:,.2f}  {desc}'
                    ))
                if apply_changes:
                    db_transaction.savepoint_commit(sid)
                else:
                    db_transaction.savepoint_rollback(sid)

        label = 'Done. refunded' if apply_changes else 'DRY-RUN done. would refund'
        self.stdout.write(self.style.SUCCESS(f'{label} {total:,.2f} across {loans_hit} loan(s).'))
