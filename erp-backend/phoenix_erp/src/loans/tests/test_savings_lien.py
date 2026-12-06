"""
A loan product's savings requirement used to be checked only when the
application was created, so a withdrawal after applying, or the approval
fees taken from savings, could leave a loan without it. It is now rechecked
at approval/disbursement (net of fees) and held as a lien on withdrawals.
Only products that set a requirement require savings.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounts.models import Account
from loans.models import LoanAccount, LoanProductFee
from loans.savings_requirement import (
    check_loan_savings, check_savings_requirement, check_withdrawal_lien, savings_shortfalls,
)

from .test_savings_requirement import _LoanEnvTestCase, _acct


class _WithLoan(_LoanEnvTestCase):
    def _loan(self, status="active", amount="150000.00", number="LN-LIEN-1"):
        gl = _acct(self.user, self.branch_a, f"Loan {number}", f"13{self._n + 50:02d}", Account.LOAN,
                   level=Account.LEVEL_CHILD, parent=self.loan_parent)
        self._n += 1
        return LoanAccount.objects.create(
            client=self.client_obj, product=self.loan_product, account=gl,
            loan_number=number, requested_amount=Decimal(amount),
            approved_amount=Decimal(amount), interest_rate=Decimal("20.00"),
            term_months=60, repayment_frequency="daily", status=status,
            owner=self.user, branch=self.branch_a,
        )


class ProductOnlyRequirementTests(_WithLoan):
    """Savings is only required where the loan product sets a requirement."""

    def test_product_without_requirement_needs_no_savings(self):
        self.loan_product.savings_requirements.all().delete()
        check_savings_requirement(self.client_obj, self.loan_product, Decimal("150000"))
        acct = self._savings(self.sav_a, Decimal("5000.00"))
        self._loan()
        check_withdrawal_lien(acct, Decimal("5000.00"))

    def test_product_requirement_still_applies(self):
        self._savings(self.sav_a, Decimal("9999.99"))
        with self.assertRaises(ValidationError):
            check_savings_requirement(self.client_obj, self.loan_product, Decimal("150000"))


class RecheckNetOfFeesTests(_WithLoan):
    def test_approval_fees_from_savings_cannot_take_client_below_requirement(self):
        income = _acct(self.user, self.branch_a, "Fee Income", "4200", Account.INCOME)
        LoanProductFee.objects.create(
            loan_product=self.loan_product, name="Risk Premium", fee_type="fixed",
            fixed_amount=Decimal("3000.00"), gl_income_account=income,
            posting_trigger="approval", owner=self.user, branch=self.branch_a,
        )
        loan = self._loan(status="pending")
        acct = self._savings(self.sav_a, Decimal("12000.00"))  # requirement on product is ₦10,000
        with self.assertRaises(ValidationError) as ctx:
            check_loan_savings(loan, "approval")
        self.assertIn("after ₦3,000.00 in fees", " ".join(ctx.exception.messages))
        Account.objects.filter(pk=acct.account_id).update(balance=Decimal("13000.00"))
        check_loan_savings(loan, "approval")


class WithdrawalLienTests(_WithLoan):
    def test_withdrawal_below_requirement_is_refused(self):
        acct = self._savings(self.sav_a, Decimal("20000.00"))
        self._loan()
        with self.assertRaises(ValidationError) as ctx:
            check_withdrawal_lien(acct, Decimal("10000.01"))
        self.assertIn("Most that can be withdrawn now: ₦10,000.00", " ".join(ctx.exception.messages))
        check_withdrawal_lien(acct, Decimal("10000.00"))

    def test_other_savings_products_are_free_when_the_product_names_one(self):
        self._savings(self.sav_a, Decimal("10000.00"))
        other = self._savings(self.sav_b, Decimal("5000.00"))
        self._loan()
        check_withdrawal_lien(other, Decimal("5000.00"))

    def test_lien_released_when_loan_paid_off(self):
        acct = self._savings(self.sav_a, Decimal("20000.00"))
        self._loan(status="paid_off")
        check_withdrawal_lien(acct, Decimal("20000.00"))

    def test_withdraw_itself_enforces_the_lien(self):
        acct = self._savings(self.sav_a, Decimal("20000.00"))
        till = _acct(self.user, self.branch_a, "Till", "1001", Account.ASSET)
        self._loan()
        with self.assertRaises(ValidationError):
            acct.withdraw(Decimal("15000.00"), cashier_account=till, transacted_by=self.user)


class ShortfallReportTests(_WithLoan):
    def test_lists_open_loans_below_requirement(self):
        self._savings(self.sav_a, Decimal("4000.00"))
        self._loan(number="LN-SHORT")
        self._loan(status="paid_off", number="LN-DONE")
        rows = savings_shortfalls(LoanAccount.objects.all())
        self.assertEqual([r["loan_number"] for r in rows], ["LN-SHORT"])
        self.assertEqual(Decimal(rows[0]["shortfall"]), Decimal("6000.00"))


class ProductProcessingFeeTests(_WithLoan):
    """
    A product's own processing fee (product form, no fee lines) used to be
    recorded only as outstanding_fees, which nothing collects. It is now taken
    from savings at approval, and approval is refused if savings can't cover it.
    """

    def setUp(self):
        super().setUp()
        self.loan_product.savings_requirements.all().delete()
        self.fee_income = _acct(self.user, self.branch_a, "Fee Income", "4200", Account.INCOME)
        self.loan_product.processing_fee_type = "percentage"
        self.loan_product.processing_fee_percentage = Decimal("2.00")
        self.loan_product.fee_income_account = self.fee_income
        self.loan_product.save()
        self.loan = self._loan(status="pending")

    def test_refused_when_savings_short(self):
        from loans.services import check_loan_fees_collectable
        self._savings(self.sav_a, Decimal("2999.99"))
        with self.assertRaises(ValidationError) as ctx:
            check_loan_fees_collectable(self.loan, "approval")
        self.assertIn("Processing fee ₦3,000.00", " ".join(ctx.exception.messages))

    def test_refused_when_product_has_no_fee_income_account(self):
        from loans.services import check_loan_fees_collectable
        self.loan_product.fee_income_account = None
        self.loan_product.save()
        self._savings(self.sav_a, Decimal("5000.00"))
        with self.assertRaises(ValidationError):
            check_loan_fees_collectable(self.loan, "approval")

    def test_collected_from_savings_once(self):
        from loans.services import check_loan_fees_collectable, collect_product_charges
        acct = self._savings(self.sav_a, Decimal("5000.00"))
        check_loan_fees_collectable(self.loan, "approval")
        LoanAccount.objects.filter(pk=self.loan.pk).update(outstanding_fees=Decimal("3000.00"))
        self.loan.refresh_from_db()
        self.assertIsNotNone(collect_product_charges(self.loan, posted_by=self.user))
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("2000.00"))
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_fees, Decimal("0.00"))
        self.assertIsNone(collect_product_charges(self.loan, posted_by=self.user))
        acct.account.refresh_from_db()
        self.assertEqual(acct.account.balance, Decimal("2000.00"))
