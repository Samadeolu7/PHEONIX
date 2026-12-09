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
