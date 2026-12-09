"""Double-approval and self-approval guards on loan repayment requests and
offline (field) payment records. Mock based: the loan/savings fixtures are
heavy, so the row-locked collaborators are replaced and the view logic is
exercised directly."""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase

from loans.models import (
    LoanAccount, LoanRepaymentRequest, OfflinePaymentRecord,
)
from loans.views import LoanRepaymentRequestViewSet, OfflinePaymentRecordViewSet
from savings.models import SavingsAccount


def _loan():
    loan = mock.MagicMock()
    loan.status = 'active'
    loan.total_outstanding = Decimal('500.00')
    sched = mock.MagicMock()

    def _filter(*a, **kw):
        q = mock.MagicMock()
        q.__iter__.return_value = iter([])
        q.order_by.return_value.first.return_value = None
        return q

    sched.filter.side_effect = _filter
    sched.exists.return_value = False
    loan.repayment_schedule = sched
    loan.record_payment.return_value = object()
    return loan


def _view(cls, record, request):
    view = cls()
    view.request = request
    view.format_kwarg = None
    view.get_object = lambda: record
    return view


class LoanRepaymentRequestApproveTests(TestCase):
    def _req(self, requested_by_id=1):
        req = mock.MagicMock()
        req.pk = 10
        req.status = LoanRepaymentRequest.STATUS_PENDING
        req.requested_by_id = requested_by_id
        req.loan_id = 20
        req.savings_account_id = 30
        req.amount = Decimal('100.00')
        req.covered_installments.all.return_value.order_by.return_value = [
            SimpleNamespace(amount_remaining=Decimal('100.00'))
        ]
        return req

    def _run(self, req, loan, savings, request, times=1):
        view = _view(LoanRepaymentRequestViewSet, req, request)
        results = []
        with mock.patch.object(LoanRepaymentRequest, 'objects') as req_mgr, \
                mock.patch.object(LoanAccount, 'objects') as loan_mgr, \
                mock.patch.object(SavingsAccount, 'objects') as sav_mgr, \
                mock.patch('loans.views.LoanRepaymentRequestSerializer') as ser:
            req_mgr.select_for_update.return_value.get.return_value = req
            loan_mgr.select_for_update.return_value.get.return_value = loan
            sav_mgr.select_for_update.return_value.get.return_value = savings
            ser.return_value.data = {}
            for _ in range(times):
                results.append(view.approve(request, pk=10))
        return results

    def _savings(self):
        s = mock.MagicMock()
        s.available_balance = Decimal('10000.00')
        return s

    def test_approving_twice_posts_once(self):
        req, loan = self._req(requested_by_id=1), _loan()
        request = SimpleNamespace(user=SimpleNamespace(pk=2), data={})
        first, second = self._run(req, loan, self._savings(), request, times=2)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)
        self.assertIn('already', second.data['detail'])
        loan.record_payment.assert_called_once()
        self.assertEqual(req.status, LoanRepaymentRequest.STATUS_POSTED)

    def test_requester_cannot_approve_own_request(self):
        req, loan = self._req(requested_by_id=2), _loan()
        request = SimpleNamespace(user=SimpleNamespace(pk=2), data={})
        (resp,) = self._run(req, loan, self._savings(), request)
        self.assertEqual(resp.status_code, 403)
        loan.record_payment.assert_not_called()
        self.assertEqual(req.status, LoanRepaymentRequest.STATUS_PENDING)


class OfflinePaymentRecordApproveTests(TestCase):
    def _rec(self, recorded_by_id=1):
        rec = mock.MagicMock()
        rec.pk = 10
        rec.status = OfflinePaymentRecord.STATUS_PENDING
        rec.recorded_by_id = recorded_by_id
        rec.loan_id = 20
        rec.amount = Decimal('100.00')
        rec.payment_mode = 'bank_transfer'
        rec.bank_reference = ''
        return rec

    def _run(self, rec, loan, request, times=1):
        view = _view(OfflinePaymentRecordViewSet, rec, request)
        results = []
        with mock.patch.object(OfflinePaymentRecord, 'objects') as rec_mgr, \
                mock.patch.object(LoanAccount, 'objects') as loan_mgr, \
                mock.patch('loans.views.PaymentRoutingService.resolve_bank_gl_account',
                           return_value=object()), \
                mock.patch('loans.views.OfflinePaymentRecordSerializer') as ser:
            rec_mgr.select_for_update.return_value.get.return_value = rec
            loan_mgr.select_for_update.return_value.get.return_value = loan
            ser.return_value.data = {}
            for _ in range(times):
                results.append(view.approve(request, pk=10))
        return results

    def test_approving_twice_posts_once(self):
        rec, loan = self._rec(recorded_by_id=1), _loan()
        request = SimpleNamespace(user=SimpleNamespace(pk=2), data={'bank_account_id': 5})
        first, second = self._run(rec, loan, request, times=2)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)
        self.assertIn('already', second.data['detail'])
        loan.record_payment.assert_called_once()
        self.assertEqual(rec.status, OfflinePaymentRecord.STATUS_POSTED)

    def test_recorder_cannot_approve_own_record(self):
        rec, loan = self._rec(recorded_by_id=2), _loan()
        request = SimpleNamespace(user=SimpleNamespace(pk=2), data={'bank_account_id': 5})
        (resp,) = self._run(rec, loan, request)
        self.assertEqual(resp.status_code, 403)
        loan.record_payment.assert_not_called()
        self.assertEqual(rec.status, OfflinePaymentRecord.STATUS_PENDING)
