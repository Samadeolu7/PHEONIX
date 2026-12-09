"""Authorisation on UserPermissionOverride update / delete / state changes."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from branches.models import Branch
from permissions.models import UserPermissionOverride
from users.models import Tenant

User = get_user_model()

URL = '/api/permissions/user-overrides/'


class UserPermissionOverrideSecurityTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Perm Co', slug='perm-co')
        self.branch = Branch.objects.create(name='HQ', code='PM1', tenant=self.tenant)

        def mk(name, **kw):
            return User.objects.create_user(
                username=name, email=f'{name}@x.com', password='pw12345678',
                tenant=self.tenant, branch=self.branch, **kw,
            )

        self.plain = mk('plain')                        # no staff flag, no grant permission
        self.granter = mk('granter', is_staff=True)     # staff but not wildcard, no roles
        self.target = mk('target')
        self.other = mk('other')
        self.target_override = UserPermissionOverride.objects.create(
            user=self.target, grant_reason='initial', granted_by=self.granter,
        )
        self.own_override = UserPermissionOverride.objects.create(
            user=self.granter, grant_reason='mine', granted_by=self.target,
        )

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _url(self, ov, suffix=''):
        return f'{URL}{ov.pk}/{suffix}'

    def test_non_admin_cannot_patch(self):
        r = self._client(self.plain).patch(self._url(self.target_override), {'grant_reason': 'x'}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_non_admin_cannot_delete_or_change_state(self):
        c = self._client(self.plain)
        self.assertEqual(c.delete(self._url(self.target_override)).status_code, 403)
        for action in ('revoke', 'suspend', 'reinstate'):
            self.assertEqual(c.post(self._url(self.target_override, f'{action}/'), {}, format='json').status_code, 403, action)
        self.assertTrue(UserPermissionOverride.objects.filter(pk=self.target_override.pk).exists())

    def test_staff_cannot_escalate_via_patch(self):
        r = self._client(self.granter).patch(self._url(self.target_override), {'can_approve': True}, format='json')
        self.assertEqual(r.status_code, 403)
        self.target_override.refresh_from_db()
        self.assertFalse(self.target_override.can_approve)

    def test_staff_cannot_edit_own_override(self):
        c = self._client(self.granter)
        r = c.patch(self._url(self.own_override), {'grant_reason': 'x'}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertIn('own permission overrides', str(r.data))
        self.assertEqual(c.delete(self._url(self.own_override)).status_code, 403)

    def test_staff_cannot_create_override_for_self(self):
        r = self._client(self.granter).post(URL, {'user': self.granter.pk, 'grant_reason': 'x'}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_user_cannot_be_changed_on_update(self):
        r = self._client(self.granter).patch(
            self._url(self.target_override), {'user': self.other.pk, 'grant_reason': 'moved'}, format='json',
        )
        self.assertEqual(r.status_code, 200, r.data)
        self.target_override.refresh_from_db()
        self.assertEqual(self.target_override.user_id, self.target.pk)
        self.assertEqual(self.target_override.grant_reason, 'moved')

    def test_granted_by_is_read_only(self):
        r = self._client(self.granter).patch(
            self._url(self.target_override), {'granted_by': self.other.pk}, format='json',
        )
        self.assertEqual(r.status_code, 200, r.data)
        self.target_override.refresh_from_db()
        self.assertEqual(self.target_override.granted_by_id, self.granter.pk)

    def test_cannot_reinstate_what_granter_could_not_grant(self):
        self.target_override.can_approve = True
        self.target_override.is_suspended = True
        self.target_override.save()
        r = self._client(self.granter).post(self._url(self.target_override, 'reinstate/'), {}, format='json')
        self.assertEqual(r.status_code, 403)
        self.target_override.refresh_from_db()
        self.assertTrue(self.target_override.is_suspended)
