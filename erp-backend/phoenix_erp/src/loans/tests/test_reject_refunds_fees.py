"""
Rejecting a loan gives back the fees already taken for it. Before, rejecting
an approved loan kept its approval fees, and the client's next application
charged them again — the client paid the processing fee twice.
"""
from datetime import date
from decimal import Decimal

from django.core.management import call_command

from loans.models import LoanAccount, LoanFeeApplication
from loans.services import apply_loan_fees, refund_loan_fees
from transactions.models import Transaction

from .test_uncollected_fees import ApprovalFeesFromSavingsTests


class RejectRefundsFeesTests(ApprovalFeesFromSavingsTests):
    def _approve_with_fees(self):
        acct = self._savings(self.sav_a, Decimal("10000.00"))
        apply_loan_fees(self.loan, "approval", posted_by=self.user)
        LoanAccount.objects.filter(pk=self.loan.pk).update(status="approved", approval_date=date.today())
        self.loan.refresh_from_db()
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("6500.00"))
        return acct

    def test_refund_puts_fees_back_in_savings(self):
        acct = self._approve_with_fees()
        result = refund_loan_fees(self.loan, self.user)
        self.assertEqual(result["refunded_total"], Decimal("3500.00"))
        self.assertEqual(result["cash_fees"], [])
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("10000.00"))
        # Done through reversals, which client statements hide.
        self.assertFalse(Transaction._base_manager.filter(
            series__code="LFAPR", is_reversed=False, is_reversal=False).exists())
        self.assertFalse(LoanFeeApplication.objects.filter(loan_account=self.loan, posted=True).exists())

    def test_refund_is_not_repeated(self):
        acct = self._approve_with_fees()
        refund_loan_fees(self.loan, self.user)
        self.assertEqual(refund_loan_fees(self.loan, self.user)["refunded_total"], Decimal("0.00"))
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("10000.00"))

    def test_command_refunds_already_rejected_loans(self):
        acct = self._approve_with_fees()
        LoanAccount.objects.filter(pk=self.loan.pk).update(status="rejected")
        call_command("refund_rejected_loan_fees")  # dry run
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("6500.00"))
        call_command("refund_rejected_loan_fees", "--apply")
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("10000.00"))
