"""Self-registration switch and tenant endpoint isolation."""
import secrets

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from branches.models import Branch
from users.models import Tenant

User = get_user_model()

REGISTER_URL = '/api/users/auth/register/'
TENANTS_URL = '/api/users/tenants/'


class SelfRegistrationTests(TestCase):
    PAYLOAD = {
        'username': 'newowner', 'email': 'new@x.com', 'password': 'Aa1!' + secrets.token_urlsafe(16),  # generated per run
        'tenant_name': 'Brand New Co',
    }

    def setUp(self):
        cache.clear()

    def test_disabled_by_default(self):
        r = APIClient().post(REGISTER_URL, self.PAYLOAD, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.data['error'], 'Self-registration is disabled.')
        self.assertFalse(Tenant.objects.filter(name='Brand New Co').exists())

    @override_settings(ALLOW_SELF_REGISTRATION=True)
    def test_works_when_enabled(self):
        r = APIClient().post(REGISTER_URL, self.PAYLOAD, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(Tenant.objects.filter(name='Brand New Co').exists())


class TenantViewSetSecurityTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Mine Co', slug='mine-co')
        self.other = Tenant.objects.create(name='Other Co', slug='other-co')
        self.branch = Branch.objects.create(name='HQ', code='TN1', tenant=self.tenant)
        self.user = User.objects.create_user(
            username='tn_user', email='tn@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        self.admin = User.objects.create_user(
            username='tn_admin', email='tna@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_system_admin=True,
        )

    def _client(self, user=None):
        c = APIClient()
        if user:
            c.force_authenticate(user)
        return c

    def test_anonymous_rejected(self):
        self.assertIn(self._client().get(TENANTS_URL).status_code, (401, 403))

    def test_list_only_shows_own_tenant(self):
        r = self._client(self.user).get(TENANTS_URL)
        self.assertEqual(r.status_code, 200)
        rows = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
        self.assertEqual([t['id'] for t in rows], [self.tenant.pk])

    def test_other_tenant_detail_is_404(self):
        self.assertEqual(self._client(self.user).get(f'{TENANTS_URL}{self.other.pk}/').status_code, 404)

    def test_normal_user_cannot_patch_or_delete_or_create(self):
        c = self._client(self.user)
        self.assertEqual(c.patch(f'{TENANTS_URL}{self.tenant.pk}/', {'name': 'Hacked'}, format='json').status_code, 403)
        self.assertEqual(c.patch(f'{TENANTS_URL}{self.other.pk}/', {'name': 'Hacked'}, format='json').status_code, 403)
        self.assertEqual(c.delete(f'{TENANTS_URL}{self.tenant.pk}/').status_code, 403)
        self.assertEqual(c.post(TENANTS_URL, {'name': 'New', 'slug': 'new'}, format='json').status_code, 403)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.name, 'Mine Co')
        self.assertTrue(Tenant.objects.filter(pk=self.tenant.pk).exists())

    def test_system_admin_sees_all_and_can_patch(self):
        c = self._client(self.admin)
        r = c.get(TENANTS_URL)
        rows = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
        self.assertEqual({t['id'] for t in rows}, {self.tenant.pk, self.other.pk})
        r = c.patch(f'{TENANTS_URL}{self.other.pk}/', {'name': 'Renamed'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)

    def test_labels_readable_by_normal_user(self):
        self.assertEqual(self._client(self.user).get(f'{TENANTS_URL}labels/').status_code, 200)


STAFF_URL = '/api/users/staff-users/'
STRONG_PW = 'N3w!Str0ngPassw0rd#7'


class StaffUserPrivilegedChangeTests(TestCase):
    """Roles / password / is_staff changes need a user administrator."""

    def setUp(self):
        from users.models import Role

        self.tenant = Tenant.objects.create(name='Staff Co', slug='staff-co')
        self.other_tenant = Tenant.objects.create(name='Staff Other Co', slug='staff-other-co')
        self.branch = Branch.objects.create(name='HQ', code='SU1', tenant=self.tenant)

        def mk(name, **kw):
            return User.objects.create_user(
                username=name, email=f'{name}@x.com', password='pw12345678',
                tenant=self.tenant, branch=self.branch, **kw,
            )

        self.clerk_role = Role.objects.create(tenant=self.tenant, name='Clerk', is_active=True)
        self.director_role = Role.objects.create(tenant=self.tenant, name='Director', is_active=True)
        self.foreign_role = Role.objects.create(tenant=self.other_tenant, name='Foreign', is_active=True)

        # Has (legacy-mode) staff-users edit rights through a plain role, but is
        # not a user administrator.
        self.clerk = mk('su_clerk')
        self.clerk.roles.add(self.clerk_role)
        self.director = mk('su_director')
        self.director.roles.add(self.director_role)
        self.colleague = mk('su_colleague')
        self.colleague.roles.add(self.clerk_role)
        self.owner = mk('su_owner')
        self.tenant.owner = self.owner
        self.tenant.save()

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(User.objects.get(pk=user.pk))
        return c

    def _url(self, user, suffix=''):
        return f'{STAFF_URL}{user.pk}/{suffix}'

    def test_non_admin_cannot_grant_themselves_director(self):
        r = self._client(self.clerk).patch(
            self._url(self.clerk), {'roles': [self.director_role.pk]}, format='json',
        )
        self.assertEqual(r.status_code, 403, getattr(r, 'data', None))
        self.assertFalse(self.clerk.roles.filter(pk=self.director_role.pk).exists())

    def test_non_admin_cannot_set_password_or_is_staff_via_patch(self):
        c = self._client(self.clerk)
        self.assertEqual(c.patch(self._url(self.colleague), {'password': STRONG_PW}, format='json').status_code, 403)
        self.assertEqual(c.patch(self._url(self.clerk), {'is_staff': True}, format='json').status_code, 403)
        self.clerk.refresh_from_db()
        self.assertFalse(self.clerk.is_staff)

    def test_non_admin_cannot_use_update_roles_or_change_password_on_others(self):
        c = self._client(self.clerk)
        r = c.post(self._url(self.colleague, 'update_roles/'), {'role_ids': [self.director_role.pk]}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(self.colleague.roles.filter(pk=self.director_role.pk).exists())
        r = c.post(self._url(self.colleague, 'change_password/'), {'new_password': STRONG_PW}, format='json')
        self.assertEqual(r.status_code, 403)
        self.colleague.refresh_from_db()
        self.assertTrue(self.colleague.check_password('pw12345678'))

    def test_harmless_field_patch_still_allowed(self):
        r = self._client(self.clerk).patch(self._url(self.clerk), {'first_name': 'Ada'}, format='json')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', None))
        self.clerk.refresh_from_db()
        self.assertEqual(self.clerk.first_name, 'Ada')

    def test_director_can_change_another_staff_members_roles(self):
        r = self._client(self.director).patch(
            self._url(self.colleague), {'roles': [self.director_role.pk]}, format='json',
        )
        self.assertEqual(r.status_code, 200, getattr(r, 'data', None))
        self.assertTrue(self.colleague.roles.filter(pk=self.director_role.pk).exists())

    def test_director_can_use_update_roles_action(self):
        r = self._client(self.director).post(
            self._url(self.colleague, 'update_roles/'), {'role_ids': [self.director_role.pk]}, format='json',
        )
        self.assertEqual(r.status_code, 200, getattr(r, 'data', None))
        self.assertTrue(self.colleague.roles.filter(pk=self.director_role.pk).exists())

    def test_director_can_reset_another_staff_members_password(self):
        r = self._client(self.director).post(
            self._url(self.colleague, 'change_password/'), {'new_password': STRONG_PW}, format='json',
        )
        self.assertEqual(r.status_code, 200, getattr(r, 'data', None))
        self.colleague.refresh_from_db()
        self.assertTrue(self.colleague.check_password(STRONG_PW))

    def test_director_cannot_reset_owner_password(self):
        r = self._client(self.director).post(
            self._url(self.owner, 'change_password/'), {'new_password': STRONG_PW}, format='json',
        )
        self.assertEqual(r.status_code, 403)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password('pw12345678'))

    def test_director_cannot_change_owner_roles(self):
        r = self._client(self.director).post(
            self._url(self.owner, 'update_roles/'), {'role_ids': [self.clerk_role.pk]}, format='json',
        )
        self.assertEqual(r.status_code, 403)

    def test_owner_can_reset_a_directors_password(self):
        r = self._client(self.owner).post(
            self._url(self.director, 'change_password/'), {'new_password': STRONG_PW}, format='json',
        )
        self.assertEqual(r.status_code, 200, getattr(r, 'data', None))

    def test_role_from_another_tenant_is_rejected(self):
        r = self._client(self.director).patch(
            self._url(self.colleague), {'roles': [self.foreign_role.pk]}, format='json',
        )
        self.assertEqual(r.status_code, 400, getattr(r, 'data', None))
        self.assertFalse(self.colleague.roles.filter(pk=self.foreign_role.pk).exists())
