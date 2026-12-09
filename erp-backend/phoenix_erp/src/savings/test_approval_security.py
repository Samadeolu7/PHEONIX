"""Savings disbursal / contribution mark-paid race hardening (mock based)."""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase

from savings import services
from savings.models import ContributionSchedule, SavingsWithdrawalRequest
from savings.views import ContributionScheduleViewSet
from users.models import Tenant

APPROVED = SavingsWithdrawalRequest.STATUS_APPROVED
COMPLETED = SavingsWithdrawalRequest.STATUS_COMPLETED


def _withdrawal(status=APPROVED):
    wr = mock.MagicMock()
    wr.pk = 1
    wr.status = status
    wr.payment_method = SavingsWithdrawalRequest.PAYMENT_CASH
    wr.cashier_account = object()
    wr.requested_by_id = 100
    wr.amount = Decimal('500.00')
    wr.savings_account_id = 7
    wr.approval_steps.filter.return_value.values_list.return_value = []
    return wr


class DisburseWithdrawalTests(TestCase):
    def setUp(self):
        self.disburser = SimpleNamespace(pk=200)

    def test_second_disburse_is_refused_and_only_one_withdrawal_posted(self):
        wr = _withdrawal()

        def fake_execute(req, user, destination_bank_account=None):
            # what the real _execute_withdrawal ends with: mark completed
            wr.status = COMPLETED

        with mock.patch.object(SavingsWithdrawalRequest, 'objects') as mgr, \
                mock.patch.object(services, '_execute_withdrawal', side_effect=fake_execute) as execute:
            # the row lock returns the same (shared) row each time, as in the DB
            mgr.select_for_update.return_value.get.return_value = wr
            services.disburse_withdrawal(wr, self.disburser)
            with self.assertRaises(ValidationError) as ctx:
                services.disburse_withdrawal(wr, self.disburser)
        self.assertIn('already have been disbursed', str(ctx.exception))
        execute.assert_called_once()

    def test_non_approved_request_is_refused(self):
        for st in (SavingsWithdrawalRequest.STATUS_PENDING, COMPLETED,
                   SavingsWithdrawalRequest.STATUS_REJECTED):
            wr = _withdrawal(status=st)
            with mock.patch.object(SavingsWithdrawalRequest, 'objects') as mgr, \
                    mock.patch.object(services, '_execute_withdrawal') as execute:
                mgr.select_for_update.return_value.get.return_value = wr
                with self.assertRaises(ValidationError):
                    services.disburse_withdrawal(wr, self.disburser)
            execute.assert_not_called()

    def test_failed_withdraw_rolls_back_cycle_break_penalty_and_keeps_status(self):
        wr = _withdrawal()
        savings_account = mock.MagicMock()
        savings_account.withdraw.side_effect = ValidationError('Insufficient funds')

        def fake_penalty(account, amount, user):
            # Stand-in for the penalty journal: a real DB write that must be
            # rolled back when the withdrawal itself then fails.
            Tenant.objects.create(name='penalty-marker', slug='penalty-marker')
            return Decimal('25.00'), object()

        with mock.patch.object(SavingsWithdrawalRequest, 'objects') as wr_mgr, \
                mock.patch('savings.services.SavingsAccount.objects') as acct_mgr, \
                mock.patch.object(services, 'apply_cycle_break_penalty', side_effect=fake_penalty):
            wr_mgr.select_for_update.return_value.get.return_value = wr
            acct_mgr.select_for_update.return_value.get.return_value = savings_account
            with self.assertRaises(ValidationError):
                services.disburse_withdrawal(wr, self.disburser)

        savings_account.withdraw.assert_called_once()
        self.assertFalse(Tenant.objects.filter(slug='penalty-marker').exists())
        self.assertEqual(wr.status, APPROVED)
        wr.save.assert_not_called()


class ContributionMarkPaidTests(TestCase):
    def test_marking_paid_twice_returns_400_and_deposits_once(self):
        schedule = mock.MagicMock()
        schedule.pk = 1
        schedule.status = ContributionSchedule.PENDING
        schedule.expected_amount = Decimal('1000.00')
        schedule.savings_account.deposit.return_value = object()

        user = SimpleNamespace(pk=5)
        request = SimpleNamespace(user=user, data={'cashier_account_id': 3})
        view = ContributionScheduleViewSet()
        view.request = request
        view.format_kwarg = None
        view.get_object = lambda: schedule

        with mock.patch('permissions.services.PermissionResolver.resolve',
                        return_value=SimpleNamespace(can_approve=True)), \
                mock.patch.object(ContributionSchedule, 'objects') as mgr, \
                mock.patch('savings.views.cash_acting_branch', return_value=None), \
                mock.patch('cash_management.services.payment_routing.PaymentRoutingService'
                           '.resolve_cashier_gl_account', return_value=object()), \
                mock.patch('savings.services.handle_first_deposit_income',
                           return_value=(None, False)), \
                mock.patch('savings.views.ContributionScheduleSerializer') as ser:
            ser.return_value.data = {}
            mgr.select_for_update.return_value.select_related.return_value.get.return_value = schedule
            first = view.mark_paid(request, pk=1)
            second = view.mark_paid(request, pk=1)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(second.data['detail'], 'Already paid.')
        schedule.savings_account.deposit.assert_called_once()
        self.assertEqual(schedule.status, ContributionSchedule.PAID)

    def test_fails_closed_when_permission_check_errors(self):
        schedule = mock.MagicMock(status=ContributionSchedule.PENDING)
        request = SimpleNamespace(user=SimpleNamespace(pk=5), data={})
        view = ContributionScheduleViewSet()
        view.request = request
        view.format_kwarg = None
        view.get_object = lambda: schedule
        with mock.patch('permissions.services.PermissionResolver.resolve',
                        side_effect=RuntimeError('boom')):
            resp = view.mark_paid(request, pk=1)
        self.assertEqual(resp.status_code, 403)
        schedule.savings_account.deposit.assert_not_called()
