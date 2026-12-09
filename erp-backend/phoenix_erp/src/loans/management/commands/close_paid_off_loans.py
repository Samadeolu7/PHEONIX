"""
Management command: close_paid_off_loans

Finds loans the client has paid off that were left open, and closes them.
The rules live in loans/payoff_cleanup.py (shared with the Loan clean-up
page, /loans/cleanup).

SAFETY:
  - Dry-run by default. Nothing is written until --apply.
  - Each loan is closed in its own transaction.

Usage:
    python manage.py close_paid_off_loans                     # dry-run, whole book
    python manage.py close_paid_off_loans --loan LN-123       # dry-run, one loan
    python manage.py close_paid_off_loans --loan LN-123 --apply
"""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand

from loans import payoff_cleanup


class Command(BaseCommand):
    help = 'Close loans that were paid off in full but left open (and reverse penalties charged after payoff).'

    def add_arguments(self, parser):
        parser.add_argument('--loan', dest='loan_number', default=None,
                            help='Only check this loan_number.')
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes. Without this, only previews.')

    def handle(self, *args, **options):
        from loans.models import LoanAccount

        qs = payoff_cleanup.candidates(LoanAccount.all_objects.all())
        if options['loan_number']:
            qs = qs.filter(loan_number=options['loan_number'])

        counts = {'applied': 0, 'dry_run_ok': 0, 'needs_review': 0}
        for loan in qs.order_by('loan_number'):
            p = payoff_cleanup.plan(loan)
            payoff = p['payoff']
            self.stdout.write(
                f'[{loan.loan_number}] {loan.client} status={loan.status} '
                f'paid off {payoff.date if payoff else "?"}; principal={loan.outstanding_principal:,.2f} '
                f'interest={loan.outstanding_interest:,.2f} fees={loan.outstanding_fees:,.2f} '
                f'penalty={loan.outstanding_penalties:,.2f}; '
                f'{len(p["late_penalties"])} penalty charge(s) after payoff = {p["late_penalty_total"]:,.2f}'
            )
            if not p['eligible']:
                self.stdout.write(self.style.WARNING(f'    needs review — {p["reason"]}'))
                counts['needs_review'] += 1
                continue
            if not options['apply']:
                counts['dry_run_ok'] += 1
                continue
            try:
                payoff_cleanup.close(loan)
            except ValidationError as exc:
                self.stdout.write(self.style.WARNING(f'    {" ".join(exc.messages)}'))
                counts['needs_review'] += 1
                continue
            self.stdout.write(self.style.SUCCESS('    closed.'))
            counts['applied'] += 1

        self.stdout.write('')
        label = 'Done.' if options['apply'] else 'DRY-RUN done.'
        self.stdout.write(self.style.SUCCESS(
            f"{label} closed={counts['applied']} would_close={counts['dry_run_ok']} "
            f"needs_review={counts['needs_review']}"
        ))
