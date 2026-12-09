"""has_object_permission enforces approval_limit against the record's own amount."""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase

from permissions.permission_classes import HasActionPermission


def _effective(limit, **flags):
    base = dict(can_view=True, can_create=True, can_edit=True, can_delete=True,
                can_approve=True, can_export=True, approval_limit=limit)
    base.update(flags)
    return SimpleNamespace(**base)


class ObjectApprovalLimitTests(TestCase):
    def setUp(self):
        self.perm = HasActionPermission()
        self.user = SimpleNamespace(is_authenticated=True, id=1, pk=1)

    def _check(self, obj, limit, action='approve', method='POST', **flags):
        request = SimpleNamespace(user=self.user, method=method, data={})
        view = SimpleNamespace(permission_module='procurement',
                               permission_page='purchase-orders', action=action)
        with mock.patch('permissions.services.PermissionResolver._is_wildcard', return_value=False), \
                mock.patch('permissions.services.PermissionResolver.resolve',
                           return_value=_effective(limit, **flags)):
            # DRF calls has_permission first, then has_object_permission on the same request.
            if not self.perm.has_permission(request, view):
                return False
            return self.perm.has_object_permission(request, view, obj)

    def test_amount_above_limit_is_rejected(self):
        obj = SimpleNamespace(total_amount=Decimal('5000.00'))
        self.assertFalse(self._check(obj, Decimal('1000.00')))
        self.assertIn('exceeds your approval limit', self.perm.message)

    def test_amount_within_limit_is_allowed(self):
        obj = SimpleNamespace(total_amount=Decimal('999.99'))
        self.assertTrue(self._check(obj, Decimal('1000.00')))

    def test_amount_equal_to_limit_is_allowed(self):
        obj = SimpleNamespace(total_amount=Decimal('1000.00'))
        self.assertTrue(self._check(obj, Decimal('1000.00')))

    def test_falls_back_to_other_amount_fields(self):
        obj = SimpleNamespace(amount=Decimal('5000.00'))
        self.assertFalse(self._check(obj, Decimal('1000.00')))
        obj = SimpleNamespace(requested_amount='5000')
        self.assertFalse(self._check(obj, Decimal('1000.00')))

    def test_no_limit_means_no_object_check(self):
        obj = SimpleNamespace(total_amount=Decimal('9999999'))
        self.assertTrue(self._check(obj, None))

    def test_object_without_amount_is_allowed(self):
        self.assertTrue(self._check(SimpleNamespace(name='x'), Decimal('1000.00')))

    def test_non_approve_action_ignores_limit(self):
        obj = SimpleNamespace(total_amount=Decimal('5000.00'))
        self.assertTrue(self._check(obj, Decimal('1000.00'), action='update', method='PATCH'))

    def test_missing_can_approve_is_rejected_before_object_check(self):
        obj = SimpleNamespace(total_amount=Decimal('1.00'))
        self.assertFalse(self._check(obj, Decimal('1000.00'), can_approve=False))

    def test_get_object_amount_prefers_total_amount(self):
        obj = SimpleNamespace(total_amount=Decimal('10'), amount=Decimal('99'))
        self.assertEqual(HasActionPermission._get_object_amount(obj), Decimal('10'))
        self.assertIsNone(HasActionPermission._get_object_amount(SimpleNamespace()))
