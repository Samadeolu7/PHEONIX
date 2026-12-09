"""
Rejecting a loan gives back the fees already taken for it. Before, rejecting
an approved loan kept its approval fees, and the client's next application
charged them again — the client paid the processing fee twice.
"""
from datetime import date
from decimal import Decimal

from django.core.management import call_command

from loans.models import LoanAccount, LoanFeeApplication
from loans.models import LoanProductFee
from loans.services import apply_loan_fees, collect_product_charges, refund_loan_fees
from transactions.models import Transaction

from accounts.models import Account

from .test_savings_requirement import _acct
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

    def test_dry_run_changes_nothing(self):
        acct = self._approve_with_fees()
        result = refund_loan_fees(self.loan, self.user, dry_run=True)
        self.assertEqual(result["refunded_total"], Decimal("3500.00"))
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("6500.00"))
        self.assertTrue(LoanFeeApplication.objects.filter(loan_account=self.loan, posted=True).exists())

    def test_cleanup_page_refunds_rejected_loan(self):
        from rest_framework.test import APIClient
        acct = self._approve_with_fees()
        LoanAccount.objects.filter(pk=self.loan.pk).update(status="rejected")
        api = APIClient()
        api.force_authenticate(user=self.user)
        resp = api.get("/api/loans/accounts/cleanup/fee-refunds/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([(r["loan_number"], r["refund_total"]) for r in resp.json()],
                         [(self.loan.loan_number, "3500.00")])
        resp = api.post(f"/api/loans/accounts/{self.loan.pk}/refund-fees/")
        self.assertEqual(resp.status_code, 200, resp.content)
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("10000.00"))
        self.assertEqual(api.get("/api/loans/accounts/cleanup/fee-refunds/").json(), [])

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

    def test_non_refundable_fee_is_kept(self):
        LoanProductFee.objects.filter(loan_product=self.loan_product, name="SMS Fee").update(is_refundable=False)
        acct = self._approve_with_fees()
        result = refund_loan_fees(self.loan, self.user)
        self.assertEqual(result["refunded_total"], Decimal("3000.00"))
        self.assertEqual(result["kept"], [("SMS Fee", Decimal("500.00"))])
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("9500.00"))
        self.assertTrue(LoanFeeApplication.objects.filter(
            loan_account=self.loan, fee_config__name="SMS Fee", posted=True).exists())


class ProductChargesRefundTests(ApprovalFeesFromSavingsTests):
    """Product-level processing fee (2%) + insurance (1%) on a ₦150,000 loan."""

    # The inherited fee-line tests don't apply: this product's fee lines are off.
    test_short_savings_is_refused_up_front = None
    test_fees_debit_savings_without_a_till = None
    test_listing_shows_loan_and_savings_available = None

    def setUp(self):
        super().setUp()
        self.loan_product.fee_lines.update(is_active=False)
        self.ins_income = _acct(self.user, self.branch_a, "Insurance Income", "4300", Account.INCOME)
        self.loan_product.processing_fee_type = "percentage"
        self.loan_product.processing_fee_percentage = Decimal("2.00")
        self.loan_product.insurance_rate = Decimal("1.00")
        self.loan_product.fee_income_account = self.fee_income
        self.loan_product.insurance_income_account = self.ins_income
        self.loan_product.save()

    def _charge(self):
        self.acct = self._savings(self.sav_a, Decimal("10000.00"))
        collect_product_charges(self.loan, posted_by=self.user)
        self.assertEqual(self._balance(), Decimal("5500.00"))

    def _balance(self):
        self.acct.account.refresh_from_db()
        return self.acct.account.balance

    def test_both_refundable_reverses_the_charge(self):
        self._charge()
        self.assertEqual(refund_loan_fees(self.loan, self.user)["refunded_total"], Decimal("4500.00"))
        self.assertEqual(self._balance(), Decimal("10000.00"))

    def test_insurance_non_refundable_refunds_processing_fee_only(self):
        self.loan_product.insurance_refundable = False
        self.loan_product.save(update_fields=["insurance_refundable"])
        self._charge()
        result = refund_loan_fees(self.loan, self.user)
        self.assertEqual(result["refunded"], [("Processing fee", Decimal("3000.00"))])
        self.assertEqual(result["kept"], [("Insurance", Decimal("1500.00"))])
        self.assertEqual(self._balance(), Decimal("8500.00"))
        # Running again refunds nothing more.
        self.assertEqual(refund_loan_fees(self.loan, self.user)["refunded_total"], Decimal("0.00"))
        self.assertEqual(self._balance(), Decimal("8500.00"))

    def test_nothing_refundable(self):
        self.loan_product.processing_fee_refundable = False
        self.loan_product.insurance_refundable = False
        self.loan_product.save()
        self._charge()
        self.assertEqual(refund_loan_fees(self.loan, self.user)["refunded_total"], Decimal("0.00"))
        self.assertEqual(self._balance(), Decimal("5500.00"))
