"""
Loans found with no savings although every loan should hold at least 10% of
the loan amount in savings. The requirement was set per loan product (per
branch copy) and checked only when the application was created, so a
product with no requirement, a withdrawal after applying, or the approval
fees taken from savings could leave a loan without it.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import override_settings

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


class DefaultRequirementTests(_WithLoan):
    def setUp(self):
        super().setUp()
        self.loan_product.savings_requirements.all().delete()

    def test_product_without_requirement_needs_ten_percent(self):
        self._savings(self.sav_a, Decimal("14999.99"))
        with self.assertRaises(ValidationError) as ctx:
            check_savings_requirement(self.client_obj, self.loan_product, Decimal("150000"))
        self.assertIn("required ₦15,000.00", " ".join(ctx.exception.messages))

    def test_any_savings_product_counts_for_the_default(self):
        self._savings(self.sav_b, Decimal("15000.00"))
        check_savings_requirement(self.client_obj, self.loan_product, Decimal("150000"))

    @override_settings(LOAN_DEFAULT_SAVINGS_REQUIREMENT_PERCENT="0")
    def test_default_can_be_turned_off(self):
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
