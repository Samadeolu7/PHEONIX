"""Approval delegation API hardening and approver selection (no self-approval)."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from automations.models import ApprovalDelegation, WorkflowRun, WorkflowTemplate
from automations.workflow_steps.approval_step import ApprovalStepHandler
from branches.models import Branch
from users.models import Role, Tenant

User = get_user_model()

URL = '/api/automations/delegations/'


class _Base(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Appr Co', slug='appr-co')
        self.other_tenant = Tenant.objects.create(name='Appr Other Co', slug='appr-other-co')
        self.branch = Branch.objects.create(name='HQ', code='AP1', tenant=self.tenant)
        self.other_branch = Branch.objects.create(name='Other HQ', code='AP2', tenant=self.other_tenant)

    def mk(self, name, tenant=None, branch=None, **kw):
        return User.objects.create_user(
            username=name, email=f'{name}@x.com', password='pw12345678',
            tenant=tenant or self.tenant, branch=branch or self.branch, **kw,
        )


@override_settings(SECURE_SSL_REDIRECT=False, SECURE_PROXY_SSL_HEADER=None)
class ApprovalDelegationApiTests(_Base):
    def setUp(self):
        super().setUp()
        self.me = self.mk('dl_me')
        self.victim = self.mk('dl_victim')
        self.colleague = self.mk('dl_colleague')
        self.stranger = self.mk('dl_stranger', tenant=self.other_tenant, branch=self.other_branch)
        self.today = timezone.now().date()

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _payload(self, **kw):
        data = {
            'delegate': self.colleague.pk,
            'start_date': str(self.today),
            'end_date': str(self.today + timedelta(days=5)),
            'reason': 'leave',
        }
        data.update(kw)
        return data

    def _existing(self):
        return ApprovalDelegation.objects.create(
            delegator=self.me, delegate=self.colleague,
            start_date=self.today, end_date=self.today + timedelta(days=5),
        )

    def test_delegator_is_always_request_user(self):
        r = self._client(self.me).post(URL, self._payload(delegator=self.victim.pk), format='json')
        self.assertEqual(r.status_code, 201, getattr(r, 'data', None))
        d = ApprovalDelegation.objects.get(pk=r.data['id'])
        self.assertEqual(d.delegator_id, self.me.pk)
        self.assertFalse(ApprovalDelegation.objects.filter(delegator=self.victim).exists())

    def test_cannot_delegate_to_self(self):
        r = self._client(self.me).post(URL, self._payload(delegate=self.me.pk), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('delegate', r.data)

    def test_cannot_delegate_to_other_tenant(self):
        r = self._client(self.me).post(URL, self._payload(delegate=self.stranger.pk), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('delegate', r.data)
        self.assertFalse(ApprovalDelegation.objects.exists())

    def test_cannot_delegate_to_inactive_user(self):
        self.colleague.is_active = False
        self.colleague.save()
        r = self._client(self.me).post(URL, self._payload(), format='json')
        self.assertEqual(r.status_code, 400)

    def test_delegate_cannot_patch_or_delete(self):
        d = self._existing()
        c = self._client(self.colleague)
        r = c.patch(f'{URL}{d.pk}/', {'delegate': self.victim.pk, 'reason': 'hijack'}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(c.delete(f'{URL}{d.pk}/').status_code, 403)
        d.refresh_from_db()
        self.assertEqual(d.delegate_id, self.colleague.pk)
        self.assertFalse(d.is_deleted)

    def test_delegator_can_patch_and_delete(self):
        d = self._existing()
        c = self._client(self.me)
        r = c.patch(f'{URL}{d.pk}/', {'reason': 'updated'}, format='json')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', None))
        d.refresh_from_db()
        self.assertEqual(d.reason, 'updated')
        self.assertIn(c.delete(f'{URL}{d.pk}/').status_code, (200, 204))


@override_settings(SECURE_SSL_REDIRECT=False, SECURE_PROXY_SSL_HEADER=None)
class ApproverSelectionTests(_Base):
    def setUp(self):
        super().setUp()
        self.initiator = self.mk('ap_initiator')
        self.manager_role = Role.objects.create(tenant=self.tenant, name='Manager', is_active=True)
        self.initiator.roles.add(self.manager_role)
        self.template = WorkflowTemplate.objects.create(
            name='Approval WF', trigger_type='manual',
            workflow_definition={'steps': [], 'initial_step': 'step1'},
            owner=self.initiator, branch=self.branch, tenant=self.tenant,
        )
        self.run = WorkflowRun.objects.create(
            template=self.template, context={},
            owner=self.initiator, created_by=self.initiator,
            branch=self.branch, tenant=self.tenant,
        )
        self.handler = ApprovalStepHandler()

    def _role_config(self):
        return {'approver_type': 'role', 'approver_role': 'Manager'}

    def test_role_approver_is_other_holder_not_initiator(self):
        other = self.mk('ap_other_mgr')
        other.roles.add(self.manager_role)
        self.assertEqual(self.handler._get_approver(self._role_config(), {}, self.run), other)

    def test_role_approver_prefers_run_branch(self):
        branch2 = Branch.objects.create(name='B2', code='AP3', tenant=self.tenant)
        elsewhere = self.mk('ap_mgr_b2', branch=branch2)
        elsewhere.roles.add(self.manager_role)
        local = self.mk('ap_mgr_local')
        local.roles.add(self.manager_role)
        self.assertEqual(self.handler._get_approver(self._role_config(), {}, self.run), local)

    def test_role_approver_ignores_inactive_and_other_tenant_holders(self):
        inactive = self.mk('ap_inactive', is_active=False)
        inactive.roles.add(self.manager_role)
        foreign_role = Role.objects.create(tenant=self.other_tenant, name='Manager', is_active=True)
        foreign = self.mk('ap_foreign', tenant=self.other_tenant, branch=self.other_branch)
        foreign.roles.add(foreign_role)
        with self.assertRaises(ValueError):
            self.handler._get_approver(self._role_config(), {}, self.run)

    def test_role_approver_raises_when_initiator_is_only_holder(self):
        with self.assertRaises(ValueError):
            self.handler._get_approver(self._role_config(), {}, self.run)

    def test_user_approver_cannot_be_initiator(self):
        cfg = {'approver_type': 'user', 'approver_id': self.initiator.pk}
        with self.assertRaises(ValueError):
            self.handler._get_approver(cfg, {}, self.run)

    def test_user_approver_other_user_is_returned(self):
        other = self.mk('ap_user_ok')
        cfg = {'approver_type': 'user', 'approver_id': other.pk}
        self.assertEqual(self.handler._get_approver(cfg, {}, self.run), other)

    def test_user_approver_from_other_tenant_is_not_found(self):
        foreign = self.mk('ap_user_foreign', tenant=self.other_tenant, branch=self.other_branch)
        cfg = {'approver_type': 'user', 'approver_id': foreign.pk}
        with self.assertRaises(User.DoesNotExist):
            self.handler._get_approver(cfg, {}, self.run)

    def test_dynamic_approver_cannot_be_initiator(self):
        cfg = {'approver_type': 'dynamic', 'approver_field': 'form.approver_id'}
        ctx = {'form': {'approver_id': self.initiator.pk}}
        with self.assertRaises(ValueError):
            self.handler._get_approver(cfg, ctx, self.run)

    def test_delegation_to_initiator_is_ignored(self):
        approver = self.mk('ap_real_approver')
        today = timezone.now().date()
        ApprovalDelegation.objects.create(
            delegator=approver, delegate=self.initiator,
            start_date=today - timedelta(days=1), end_date=today + timedelta(days=1),
        )
        self.assertEqual(self.handler._check_delegation(approver, self.run, {}), approver)

    def test_delegation_to_someone_else_still_applies(self):
        approver = self.mk('ap_real_approver2')
        stand_in = self.mk('ap_stand_in')
        today = timezone.now().date()
        ApprovalDelegation.objects.create(
            delegator=approver, delegate=stand_in,
            start_date=today - timedelta(days=1), end_date=today + timedelta(days=1),
        )
        self.assertEqual(self.handler._check_delegation(approver, self.run, {}), stand_in)
