"""Cash transfer (cashier → bank) approval follows the roles & permissions
matrix: can_approve on cash-management:cash-transfers, within the approval
limit, never by the person who raised or submitted the transfer.

The frontend's Approve / Reject / Post buttons call /submit/, /approve/,
/reject/ and /post/ — those routes must exist and be gated by this check.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse, NoReverseMatch

from cash_management.models import CashTransfer
from cash_management.serializers import CashTransferSerializer
from cash_management.views import CashTransferViewSet, check_cash_transfer_approval

User = get_user_model()

RESOLVE = 'permissions.services.PermissionResolver.resolve'
WILDCARD = 'permissions.services.PermissionResolver._is_wildcard'


def _grant(can_approve=True, approval_limit=None):
    return SimpleNamespace(can_approve=can_approve, approval_limit=approval_limit)


class CashTransferApprovalCheckTests(TestCase):
    def setUp(self):
        self.maker = User.objects.create_user(username='maker', password='x')
        self.supervisor = User.objects.create_user(username='supervisor', password='x')
        self.transfer = CashTransfer(
            amount=Decimal('50000.00'), status='pending',
            created_by=self.maker, submitted_by=self.maker,
        )

    def test_supervisor_with_matrix_grant_may_approve(self):
        with patch(WILDCARD, return_value=False), patch(RESOLVE, return_value=_grant()) as resolve:
            self.assertIsNone(check_cash_transfer_approval(self.supervisor, self.transfer))
        kwargs = resolve.call_args.kwargs
        self.assertEqual((kwargs['module'], kwargs['page']), ('cash-management', 'cash-transfers'))

    def test_without_matrix_grant_forbidden(self):
        with patch(WILDCARD, return_value=False), patch(RESOLVE, return_value=_grant(False)):
            self.assertIsNotNone(check_cash_transfer_approval(self.supervisor, self.transfer))

    def test_approval_limit_enforced(self):
        with patch(WILDCARD, return_value=False), \
                patch(RESOLVE, return_value=_grant(approval_limit=Decimal('10000'))):
            self.assertIn('approval limit', check_cash_transfer_approval(self.supervisor, self.transfer))
        with patch(WILDCARD, return_value=False), \
                patch(RESOLVE, return_value=_grant(approval_limit=Decimal('50000'))):
            self.assertIsNone(check_cash_transfer_approval(self.supervisor, self.transfer))

    def test_maker_cannot_approve_own_transfer_even_with_grant(self):
        with patch(WILDCARD, return_value=True), patch(RESOLVE, return_value=_grant()):
            self.assertIsNotNone(check_cash_transfer_approval(self.maker, self.transfer))

    def test_serializer_can_approve_flag_matches_check(self):
        request = SimpleNamespace(user=self.supervisor)
        with patch(WILDCARD, return_value=False), patch(RESOLVE, return_value=_grant()):
            self.assertTrue(CashTransferSerializer(context={'request': request}).get_can_approve(self.transfer))
        with patch(WILDCARD, return_value=False), patch(RESOLVE, return_value=_grant(False)):
            self.assertFalse(CashTransferSerializer(context={'request': request}).get_can_approve(self.transfer))
        draft = CashTransfer(amount=Decimal('1'), status='draft', created_by=self.maker)
        self.assertFalse(CashTransferSerializer(context={'request': request}).get_can_approve(draft))


class CashTransferRoutesTests(TestCase):
    def test_frontend_workflow_routes_exist(self):
        for name in ('submit', 'approve', 'reject', 'post-to-gl'):
            try:
                url = reverse(f'cash_management:cash-transfer-{name}', kwargs={'pk': 1})
            except NoReverseMatch:
                self.fail(f'no route for cash transfer {name}')
            self.assertTrue(url.endswith(
                '/cash-transfers/1/%s/' % ('post' if name == 'post-to-gl' else name)), url)

    def test_approval_actions_skip_generic_flag_check(self):
        from permissions.permission_classes import HasActionPermission
        for action_name, gated in (('approve', False), ('reject', False), ('post_to_gl', False),
                                   ('list', True), ('create', True), ('submit', True)):
            view = CashTransferViewSet()
            view.action = action_name
            has = any(isinstance(p, HasActionPermission) for p in view.get_permissions())
            self.assertEqual(has, gated, action_name)
