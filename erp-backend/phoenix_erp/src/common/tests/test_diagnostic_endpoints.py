"""Diagnostic endpoints must be authenticated and system-admin only."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from branches.models import Branch
from users.models import Tenant

User = get_user_model()

URLS = ['/api/debug/migration-snapshot/', '/api/common/diagnostics/migration/']


class DiagnosticEndpointSecurityTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Diag Co', slug='diag-co')
        self.branch = Branch.objects.create(name='HQ', code='DG1', tenant=self.tenant)
        self.staff = User.objects.create_user(
            username='diag_staff', email='ds@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_staff=True,
        )
        self.admin = User.objects.create_user(
            username='diag_admin', email='da@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch, is_system_admin=True,
        )

    def _client(self, user=None):
        c = APIClient()
        if user:
            c.force_authenticate(user)
        return c

    def test_anonymous_rejected(self):
        for url in URLS:
            self.assertIn(self._client().get(url).status_code, (401, 403), url)

    def test_non_system_admin_forbidden_even_if_staff(self):
        for url in URLS:
            self.assertEqual(self._client(self.staff).get(url).status_code, 403, url)

    def test_system_admin_without_tenant_param_uses_own_tenant(self):
        r = self._client(self.admin).get('/api/common/diagnostics/migration/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['tenant']['id'], self.tenant.pk)

    def test_system_admin_with_no_tenant_gets_400(self):
        orphan = User.objects.create_user(
            username='orphan_admin', email='oa@x.com', password='pw12345678', is_system_admin=True,
        )
        r = self._client(orphan).get('/api/common/diagnostics/migration/')
        self.assertEqual(r.status_code, 400)
        r = self._client(orphan).get('/api/debug/migration-snapshot/', {'branch': 'DG1'})
        self.assertEqual(r.status_code, 400)
