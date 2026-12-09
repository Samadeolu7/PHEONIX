"""
Paying the whole balance closes the loan. Before, when the repayment schedule
didn't add up to the loan's own outstanding interest (schedule drift), a full
payment drove principal below zero and left interest owing; the balances
netted to zero but the loan was only closed when principal was exactly zero,
so it stayed active and the daily job kept charging penalties on it.
"""
from decimal import Decimal

from django.core.management import call_command

from accounts.models import Account
from loans.models import LoanAccount
from .test_payment_allocation import PaymentAllocationFollowsScheduleTestCase, _disburse_as_legacy


class PayoffClosesLoanTests(PaymentAllocationFollowsScheduleTestCase):
    def _loan(self, n=1):
        account = Account.objects.create(
            name=f"LN-PAYOFF-{n}", code=f"13910{n}",
            account_type=Account.LOAN, account_level=Account.LEVEL_CHILD,
            parent=self.loan_parent, owner=self.owner, created_by=self.owner, branch=self.branch,
        )
        loan = LoanAccount.objects.create(
            client=self.client, product=self.product, account=account,
            loan_number=f"LN-PAYOFF-{n}", requested_amount=Decimal("100000.00"),
            interest_rate=Decimal("15.00"), term_months=6, repayment_frequency="monthly",
            status="pending", owner=self.owner, branch=self.branch,
        )
        loan.approve(user=self.approver)
        _disburse_as_legacy(loan, self.cash_account, self.approver)
        # Interest is credited to income as it is collected (not to the loan's
        # receivable), so a payoff leaves the loan's ledger account at zero.
        self.product.interest_income_account = self.interest_income_account
        self.product.save(update_fields=["interest_income_account"])
        loan.refresh_from_db()
        return loan

    def _assert_closed(self, loan):
        loan.refresh_from_db()
        self.assertEqual(loan.status, "paid_off")
        self.assertEqual(loan.total_outstanding, Decimal("0.00"))
        self.assertEqual(loan.outstanding_principal, Decimal("0.00"))
        self.assertFalse(loan.repayment_schedule.exclude(status__in=["paid", "restructured"]).exists())

    def test_full_payment_closes_loan_despite_schedule_drift(self):
        loan = self._loan()
        # Aggregate interest carries 100.00 the schedule rows don't.
        LoanAccount.objects.filter(pk=loan.pk).update(
            outstanding_interest=loan.outstanding_interest + Decimal("100.00"))
        loan.refresh_from_db()
        loan.record_payment(amount=loan.total_outstanding, payment_account=self.cash_account,
                            received_by=self.approver)
        self._assert_closed(loan)

    def test_full_payment_with_penalty_closes_loan(self):
        loan = self._loan()
        LoanAccount.objects.filter(pk=loan.pk).update(outstanding_penalties=Decimal("333.33"))
        loan.refresh_from_db()
        loan.record_payment(amount=loan.total_outstanding, payment_account=self.cash_account,
                            received_by=self.approver)
        self._assert_closed(loan)

    def test_partial_payment_does_not_close(self):
        loan = self._loan()
        loan.record_payment(amount=Decimal("1000.00"), payment_account=self.cash_account,
                            received_by=self.approver)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "active")

    def test_command_closes_loan_left_open_after_payoff(self):
        loan = self._loan()
        loan.record_payment(amount=loan.total_outstanding, payment_account=self.cash_account,
                            received_by=self.approver)
        # Reproduce the old outcome: balances net to zero, loan still active.
        LoanAccount.objects.filter(pk=loan.pk).update(
            status="active", closed_date=None,
            outstanding_principal=Decimal("-100.00"), outstanding_interest=Decimal("100.00"))
        loan.repayment_schedule.filter(installment_number=6).update(status="overdue")
        call_command("close_paid_off_loans")  # dry run
        loan.refresh_from_db()
        self.assertEqual(loan.status, "active")
        call_command("close_paid_off_loans", "--apply")
        self._assert_closed(loan)

    def test_command_leaves_genuinely_open_loans_alone(self):
        loan = self._loan()
        call_command("close_paid_off_loans", "--apply")
        loan.refresh_from_db()
        self.assertEqual(loan.status, "active")

    def test_cleanup_page_lists_and_closes(self):
        from rest_framework.test import APIClient
        loan = self._loan()
        loan.record_payment(amount=loan.total_outstanding, payment_account=self.cash_account,
                            received_by=self.approver)
        LoanAccount.objects.filter(pk=loan.pk).update(
            status="active", closed_date=None,
            outstanding_principal=Decimal("-100.00"), outstanding_interest=Decimal("100.00"))
        other = self._loan(2)  # genuinely open: not listed

        api = APIClient()
        api.force_authenticate(user=self.owner)
        resp = api.get("/api/loans/accounts/cleanup/paid-off-open/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.json()
        self.assertEqual([r["loan_number"] for r in rows], [loan.loan_number])
        self.assertTrue(rows[0]["eligible"])

        resp = api.post(f"/api/loans/accounts/{loan.pk}/close-paid-off/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self._assert_closed(loan)

        resp = api.post(f"/api/loans/accounts/{other.pk}/close-paid-off/")
        self.assertEqual(resp.status_code, 400, resp.content)
        other.refresh_from_db()
        self.assertEqual(other.status, "active")


class LegacyAndKoboTests(PayoffClosesLoanTests):
    """Legacy loans repaid before the migration; kobo residues cleared to a control account."""

    # Only the tests below; the inherited ones already run in the parent class.
    test_full_payment_closes_loan_despite_schedule_drift = None
    test_full_payment_with_penalty_closes_loan = None
    test_partial_payment_does_not_close = None
    test_command_closes_loan_left_open_after_payoff = None
    test_command_leaves_genuinely_open_loans_alone = None
    test_cleanup_page_lists_and_closes = None
    test_payment_covering_one_installment_does_not_drain_whole_term_interest = None

    def _legacy_settled(self, n):
        """A loan imported with nothing owed and no repayment in the system."""
        loan = self._loan(n)
        loan.repayment_schedule.update(status="overdue")
        loan.repayment_schedule.filter(installment_number=1).update(payment_date="2026-03-01")
        LoanAccount.objects.filter(pk=loan.pk).update(
            origin=LoanAccount.ORIGIN_LEGACY_IMPORT,
            outstanding_principal=0, outstanding_interest=0, outstanding_fees=0, outstanding_penalties=0,
        )
        # Its GL account was imported at zero too.
        Account.objects.filter(pk=loan.account_id).update(balance=0)
        loan.refresh_from_db()
        return loan

    def _post_kobo(self, loan, amount):
        """Leave `amount` on the loan's GL account and loan balance."""
        from transactions.models import Transaction, TransactionEntry, TransactionSeries
        series, _ = TransactionSeries.objects.get_or_create(code="TST", defaults={"description": "t"})
        t = Transaction.objects.create(series=series, date=loan.disbursement_date, description="t",
                                       owner=self.owner, branch=self.branch, created_by=self.owner)
        TransactionEntry.objects.create(transaction=t, account=loan.account, side=TransactionEntry.DEBIT, amount=amount)
        TransactionEntry.objects.create(transaction=t, account=self.cash_account, side=TransactionEntry.CREDIT, amount=amount)
        t.post()
        LoanAccount.objects.filter(pk=loan.pk).update(outstanding_interest=amount)
        loan.refresh_from_db()

    def test_legacy_loan_without_repayment_closes(self):
        from loans import payoff_cleanup
        loan = self._legacy_settled(3)
        p = payoff_cleanup.plan(loan)
        self.assertTrue(p["eligible"], p["reason"])
        payoff_cleanup.close(loan)
        self._assert_closed(loan)
        self.assertEqual(str(loan.closed_date), "2026-03-01")

    def test_native_loan_without_repayment_needs_review(self):
        from loans import payoff_cleanup
        loan = self._legacy_settled(4)
        LoanAccount.objects.filter(pk=loan.pk).update(origin=LoanAccount.ORIGIN_NATIVE)
        loan.refresh_from_db()
        self.assertFalse(payoff_cleanup.plan(loan)["eligible"])

    def test_kobo_is_cleared_to_rounding_differences(self):
        from loans import payoff_cleanup
        loan = self._legacy_settled(5)
        self._post_kobo(loan, Decimal("0.04"))
        payoff_cleanup.close(loan)
        self._assert_closed(loan)
        loan.account.refresh_from_db()
        rounding = Account.objects.get(branch=self.branch, code="5390")
        self.assertEqual(rounding.name, "Rounding Differences")
        self.assertEqual(rounding.account_type, Account.EXPENSE)
        self.assertEqual(loan.account.balance, Decimal("0.00"))
        self.assertEqual(rounding.balance, Decimal("0.04"))

    def test_more_than_kobo_on_ledger_needs_review(self):
        from loans import payoff_cleanup
        loan = self._legacy_settled(6)
        Account.objects.filter(pk=loan.account_id).update(balance=Decimal("500.00"))
        loan.refresh_from_db()
        self.assertFalse(payoff_cleanup.plan(loan)["eligible"])

    def test_close_all_endpoint(self):
        from rest_framework.test import APIClient
        a = self._legacy_settled(7)
        b = self._legacy_settled(8)
        self._post_kobo(b, Decimal("0.03"))
        review = self._legacy_settled(9)
        LoanAccount.objects.filter(pk=review.pk).update(origin=LoanAccount.ORIGIN_NATIVE)
        api = APIClient()
        api.force_authenticate(user=self.owner)
        resp = api.post("/api/loans/accounts/cleanup/close-all-paid-off/")
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(sorted(r["loan_number"] for r in body["closed"]), sorted([a.loan_number, b.loan_number]))
        self.assertEqual([r["loan_number"] for r in body["skipped"]], [review.loan_number])
        self._assert_closed(a)
        self._assert_closed(b)
        review.refresh_from_db()
        self.assertEqual(review.status, "active")
