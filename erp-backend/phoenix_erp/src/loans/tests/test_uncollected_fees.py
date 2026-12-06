"""
Fees that should have been posted but weren't.

Production: LN-20261126-2B9F99 went live without its processing fee. Fees due
at approval/disbursement are posted after the loan action succeeds, and a
failure (e.g. the person disbursing has no till in the client's branch) only
came back as a warning that no screen displayed, so nobody knew. The loan
detail now lists such fees (``uncollected_fees``) so they can be collected.

The same screen showed a blank "Product": the serializer read
``product.name`` but a LoanProduct's name lives on ``product.product.name``.
"""
from datetime import date, timedelta
from decimal import Decimal

from loans.models import LoanAccount, LoanProductFee, LoanFeeApplication
from loans.serializers import LoanAccountDetailSerializer
from loans.services import uncollected_loan_fees

from .test_savings_requirement import _LoanEnvTestCase, _acct
from accounts.models import Account


class UncollectedFeesTests(_LoanEnvTestCase):
    def setUp(self):
        super().setUp()
        self.loan_product.savings_requirements.all().delete()
        self.fee_income = _acct(self.user, self.branch_a, "Fee Income", "4200", Account.INCOME)
        self.fee = LoanProductFee.objects.create(
            loan_product=self.loan_product, name="Processing Fee",
            fee_type="percentage", percentage=Decimal("2.00"),
            gl_income_account=self.fee_income, posting_trigger="disbursement",
            debit_destination="cashier", owner=self.user, branch=self.branch_a,
        )
        gl = _acct(self.user, self.branch_a, "Loan GL", "1301", Account.LOAN,
                   level=Account.LEVEL_CHILD, parent=self.loan_parent)
        self.loan = LoanAccount.objects.create(
            client=self.client_obj, product=self.loan_product, account=gl,
            loan_number="LN-FEE-1", requested_amount=Decimal("150000.00"),
            approved_amount=Decimal("150000.00"), interest_rate=Decimal("20.00"),
            term_months=60, repayment_frequency="daily", status="pending",
            owner=self.user, branch=self.branch_a,
        )

    def test_not_listed_before_disbursement(self):
        self.assertEqual(uncollected_loan_fees(self.loan), [])

    def test_listed_when_disbursed_without_posting(self):
        LoanAccount.objects.filter(pk=self.loan.pk).update(
            status="active", approval_date=date.today(), disbursement_date=date.today(),
            original_disbursement_date=date.today(),
        )
        self.loan.refresh_from_db()
        fees = uncollected_loan_fees(self.loan)
        self.assertEqual(len(fees), 1)
        self.assertEqual(fees[0]["name"], "Processing Fee")
        self.assertEqual(Decimal(fees[0]["amount"]), Decimal("3000.00"))
        self.assertEqual(fees[0]["posting_trigger"], "disbursement")

    def test_not_listed_once_posted(self):
        LoanAccount.objects.filter(pk=self.loan.pk).update(
            status="active", disbursement_date=date.today(),
            original_disbursement_date=date.today(),
        )
        self.loan.refresh_from_db()
        LoanFeeApplication.objects.create(
            loan_account=self.loan, fee_config=self.fee,
            calculated_amount=Decimal("3000.00"), posted=True,
            owner=self.user, branch=self.branch_a,
        )
        self.assertEqual(uncollected_loan_fees(self.loan), [])

    def test_loans_disbursed_before_the_fee_existed_are_not_flagged(self):
        earlier = date.today() - timedelta(days=30)
        LoanAccount.objects.filter(pk=self.loan.pk).update(
            status="active", disbursement_date=earlier, original_disbursement_date=earlier,
        )
        self.loan.refresh_from_db()
        self.assertEqual(uncollected_loan_fees(self.loan), [])

    def test_detail_serializer_shows_product_name_and_uncollected_fees(self):
        LoanAccount.objects.filter(pk=self.loan.pk).update(
            status="active", disbursement_date=date.today(),
            original_disbursement_date=date.today(),
        )
        self.loan.refresh_from_db()
        data = LoanAccountDetailSerializer(self.loan).data
        self.assertEqual(data["product_name"], "Weekly Loan")
        self.assertEqual(len(data["uncollected_fees"]), 1)


class ApprovalFeesFromSavingsTests(UncollectedFeesTests.__bases__[0]):
    """Approval/disbursement fees always come from savings, whatever the fee line says."""

    def setUp(self):
        super().setUp()
        self.loan_product.savings_requirements.all().delete()
        self.fee_income = _acct(self.user, self.branch_a, "Fee Income", "4200", Account.INCOME)
        for name, amt in (("Risk Premium", "3000.00"), ("SMS Fee", "500.00")):
            LoanProductFee.objects.create(
                loan_product=self.loan_product, name=name, fee_type="fixed",
                fixed_amount=Decimal(amt), gl_income_account=self.fee_income,
                posting_trigger="approval", debit_destination="cashier",
                owner=self.user, branch=self.branch_a,
            )
        gl = _acct(self.user, self.branch_a, "Loan GL", "1302", Account.LOAN,
                   level=Account.LEVEL_CHILD, parent=self.loan_parent)
        self.loan = LoanAccount.objects.create(
            client=self.client_obj, product=self.loan_product, account=gl,
            loan_number="LN-FEE-2", requested_amount=Decimal("150000.00"),
            interest_rate=Decimal("20.00"), term_months=60,
            repayment_frequency="daily", status="pending",
            owner=self.user, branch=self.branch_a,
        )

    def test_short_savings_is_refused_up_front(self):
        from django.core.exceptions import ValidationError
        from loans.services import check_loan_fees_collectable
        self._savings(self.sav_a, Decimal("3200.00"))
        with self.assertRaises(ValidationError) as ctx:
            check_loan_fees_collectable(self.loan, "approval")
        self.assertIn("Deposit into the client's savings first", " ".join(ctx.exception.messages))

    def test_fees_debit_savings_without_a_till(self):
        from loans.services import apply_loan_fees, check_loan_fees_collectable
        acct = self._savings(self.sav_a, Decimal("10000.00"))
        check_loan_fees_collectable(self.loan, "approval")
        apps = apply_loan_fees(self.loan, "approval", posted_by=self.user)  # no cashier_account
        self.assertEqual(len(apps), 2)
        self.assertTrue(all(a.posted and a.debit_destination_used == "savings" for a in apps))
        self.assertTrue(all(a.savings_account_debited_id == acct.pk for a in apps))
        LoanAccount.objects.filter(pk=self.loan.pk).update(status="approved", approval_date=date.today())
        self.loan.refresh_from_db()
        self.assertEqual(uncollected_loan_fees(self.loan), [])

    def test_listing_shows_loan_and_savings_available(self):
        from loans.services import loans_with_uncollected_fees
        self._savings(self.sav_a, Decimal("1000.00"))
        LoanAccount.objects.filter(pk=self.loan.pk).update(status="active", approval_date=date.today())
        rows = loans_with_uncollected_fees(LoanAccount.objects.all())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["loan_number"], "LN-FEE-2")
        self.assertEqual(Decimal(rows[0]["total"]), Decimal("3500.00"))
        self.assertEqual(Decimal(rows[0]["savings_available"]), Decimal("1000.00"))


class TenantlessFeeApplicationTests(ApprovalFeesFromSavingsTests):
    """
    Production: "duplicate key value violates unique constraint" on Collect.
    Fee records saved with no tenant were hidden by the tenant-scoped manager,
    so posted fees showed as uncollected and collecting tried to insert again.
    """

    def _tenantless_app(self, fee, posted):
        app = LoanFeeApplication.objects.create(
            loan_account=self.loan, fee_config=fee, calculated_amount=fee.fixed_amount,
            posted=posted, owner=self.user, branch=self.branch_a,
        )
        LoanFeeApplication._base_manager.filter(pk=app.pk).update(tenant=None)
        return app

    def test_posted_tenantless_fees_are_not_listed_or_charged_again(self):
        from loans.services import apply_loan_fees
        for fee in self.loan_product.fee_lines.all():
            self._tenantless_app(fee, posted=True)
        LoanAccount.objects.filter(pk=self.loan.pk).update(status="active", approval_date=date.today())
        self.loan.refresh_from_db()
        self.assertEqual(uncollected_loan_fees(self.loan), [])
        apps = apply_loan_fees(self.loan, "approval", posted_by=self.user)  # no savings needed: nothing to post
        self.assertEqual(len(apps), 2)
        self.assertEqual(LoanFeeApplication._base_manager.filter(loan_account=self.loan).count(), 2)

    def test_unposted_tenantless_fee_is_posted_without_duplicate(self):
        from loans.services import apply_loan_fees
        self._savings(self.sav_a, Decimal("10000.00"))
        for fee in self.loan_product.fee_lines.all():
            self._tenantless_app(fee, posted=False)
        apps = apply_loan_fees(self.loan, "approval", posted_by=self.user)
        self.assertTrue(all(a.posted for a in apps))
        self.assertEqual(LoanFeeApplication._base_manager.filter(loan_account=self.loan).count(), 2)
