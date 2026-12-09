"""An override's NULL approval_limit inherits the role limit; it is never unlimited."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from branches.models import Branch
from pages.models import Module
from permissions.models import (
    SCOPE_OWN_BRANCH, RolePermissionPolicy, UserPermissionOverride,
)
from permissions.services import PermissionResolver
from users.models import Role, Tenant

User = get_user_model()


class OverrideApprovalLimitTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Limit Co', slug='limit-co')
        self.branch = Branch.objects.create(name='HQ', code='LM1', tenant=self.tenant)
        self.user = User.objects.create_user(
            username='limited', email='limited@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        self.granter = User.objects.create_user(
            username='lim_granter', email='lg@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_staff=True,
        )
        self.module, _ = Module.objects.get_or_create(
            owner=None, branch=None, code='limit_mod',
            defaults={'name': 'Limit Module', 'icon': 'Box', 'order': 90, 'is_active': True},
        )
        role = Role.objects.create(
            tenant=self.tenant, name='Approver', default_scope=Role.SCOPE_OWN_BRANCH, is_active=True,
        )
        RolePermissionPolicy.objects.create(
            role=role, module=self.module, can_view=True, can_approve=True,
            scope=SCOPE_OWN_BRANCH, approval_limit=Decimal('500000.00'),
        )
        self.user.roles.add(role)

    def _override(self, limit):
        return UserPermissionOverride.objects.create(
            user=self.user, module=self.module, can_view=True,
            approval_limit=limit, granted_by=self.granter, grant_reason='test',
            expiry_type=UserPermissionOverride.EXPIRY_DATE,
            expires_at=timezone.now() + timedelta(days=3),
        )

    def test_null_limit_on_non_permanent_override_inherits_role_limit(self):
        ov = self._override(None)
        eff = PermissionResolver.resolve(self.user, module=self.module)
        self.assertEqual(eff.approval_limit, Decimal('500000.00'))
        self.assertFalse(PermissionResolver.override_exceeds_role(ov))

    def test_null_limit_with_duration_expiry_inherits_role_limit(self):
        UserPermissionOverride.objects.create(
            user=self.user, module=self.module, can_view=True, approval_limit=None,
            granted_by=self.granter, grant_reason='test',
            expiry_type=UserPermissionOverride.EXPIRY_DURATION, expire_after_hours=48,
        )
        eff = PermissionResolver.resolve(self.user, module=self.module)
        self.assertEqual(eff.approval_limit, Decimal('500000.00'))

    def test_higher_explicit_limit_applies_and_is_elevated(self):
        ov = self._override(Decimal('1000000.00'))
        eff = PermissionResolver.resolve(self.user, module=self.module)
        self.assertEqual(eff.approval_limit, Decimal('1000000.00'))
        self.assertTrue(PermissionResolver.override_exceeds_role(ov))

    def test_lower_explicit_limit_applies_and_is_not_elevated(self):
        ov = self._override(Decimal('100000.00'))
        eff = PermissionResolver.resolve(self.user, module=self.module)
        self.assertEqual(eff.approval_limit, Decimal('100000.00'))
        self.assertFalse(PermissionResolver.override_exceeds_role(ov))
