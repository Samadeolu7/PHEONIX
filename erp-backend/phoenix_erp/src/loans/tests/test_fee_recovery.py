"""
Fees a client's savings couldn't cover are taken from their next savings
deposit: what's available now (part of a fee if need be), never below the
account's minimum and never negative, the rest from later deposits.
"""
from datetime import date
from decimal import Decimal

from accounts.models import Account
from loans.models import LoanAccount, LoanFeeApplication
from loans.services import recover_fees_from_savings, uncollected_loan_fees

from .test_uncollected_fees import ApprovalFeesFromSavingsTests


class FeeRecoveryTests(ApprovalFeesFromSavingsTests):
    """Loan LN-FEE-2 owes Risk Premium ₦3,000 + SMS Fee ₦500 at approval, uncollected."""

    def setUp(self):
        super().setUp()
        LoanAccount.objects.filter(pk=self.loan.pk).update(status="active", approval_date=date.today())
        self.loan.refresh_from_db()
        self.till = Account.objects.create(
            name="Till", code="1009", account_type=Account.ASSET,
            account_level=Account.LEVEL_PARENT, owner=self.user, created_by=self.user, branch=self.branch_a,
        )

    def _owed(self):
        return sum((Decimal(f["amount"]) for f in uncollected_loan_fees(self.loan)), Decimal("0"))

    def test_takes_what_is_there_and_never_goes_negative(self):
        acct = self._savings(self.sav_a, Decimal("2000.00"))
        result = recover_fees_from_savings(self.client_obj, posted_by=self.user, loans=[self.loan])
        self.assertEqual(result["collected"], Decimal("2000.00"))
        self.assertEqual(result["remaining"], Decimal("1500.00"))
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("0.00"))
        self.assertEqual(self._owed(), Decimal("1500.00"))

    def test_minimum_balance_is_kept(self):
        acct = self._savings(self.sav_a, Decimal("2000.00"))
        acct.minimum_balance = Decimal("500.00")
        acct.save(update_fields=["minimum_balance"])
        result = recover_fees_from_savings(self.client_obj, posted_by=self.user, loans=[self.loan])
        self.assertEqual(result["collected"], Decimal("1500.00"))
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("500.00"))

    def test_no_savings_collects_nothing(self):
        self._savings(self.sav_a, Decimal("0.00"))
        result = recover_fees_from_savings(self.client_obj, posted_by=self.user, loans=[self.loan])
        self.assertEqual(result["collected"], Decimal("0.00"))
        self.assertEqual(self._owed(), Decimal("3500.00"))

    def test_next_deposits_collect_the_rest(self):
        acct = self._savings(self.sav_a, Decimal("0.00"))
        acct.deposit(Decimal("1000.00"), cashier_account=self.till, transacted_by=self.user)
        self.assertEqual(self._owed(), Decimal("2500.00"))
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("0.00"))

        acct.refresh_from_db()
        acct.deposit(Decimal("5000.00"), cashier_account=self.till, transacted_by=self.user)
        self.assertEqual(self._owed(), Decimal("0.00"))
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("2500.00"))
        apps = LoanFeeApplication._base_manager.filter(loan_account=self.loan)
        self.assertTrue(all(a.posted and a.amount_collected == a.calculated_amount for a in apps))

        # Nothing left to collect: a later deposit stays whole.
        acct.refresh_from_db()
        acct.deposit(Decimal("700.00"), cashier_account=self.till, transacted_by=self.user)
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("3200.00"))
