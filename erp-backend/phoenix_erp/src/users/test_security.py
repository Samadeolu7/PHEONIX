"""Self-registration switch and tenant endpoint isolation."""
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
        'username': 'newowner', 'email': 'new@x.com', 'password': 'Str0ng!Passw0rd#42',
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
