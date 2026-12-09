"""Server-side control of expense approval state (serializer level)."""
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from accounts.models import Account, AccountCategory
from branches.models import Branch
from common.managers import set_current_tenant
from expenses.models import Expense, ExpenseCategory
from expenses.serializers import (
    ExpenseApproveSerializer,
    ExpensePostSerializer,
    ExpenseSerializer,
)
from users.models import Tenant

User = get_user_model()


class ExpenseSerializerSecurityTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='ExpSec Co', slug='expsec-co')
        set_current_tenant(self.tenant)
        self.addCleanup(set_current_tenant, None)
        self.branch = Branch.objects.create(name='HQ', code='ES1', tenant=self.tenant)
        self.user = User.objects.create_user(
            username='es_user', email='es@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        cat = AccountCategory.objects.create(
            name='Expenses', code_prefix='5', section=5, owner=self.user, branch=self.branch,
        )
        self.expense_account = Account.objects.create(
            name='Office Supplies', code='5010', account_type='EXPENSE',
            account_level='PARENT', category=cat, owner=self.user,
            branch=self.branch, created_by=self.user,
        )
        self.category = ExpenseCategory.objects.create(
            name='Office', code='OFF', expense_account=self.expense_account,
            requires_approval=True, approval_threshold=Decimal('1000.00'),
            branch=self.branch, owner=self.user,
        )
        self.context = {'request': SimpleNamespace(user=self.user)}

    def _payload(self, **kw):
        data = {
            'category': self.category.pk,
            'expense_date': str(timezone.now().date()),
            'description': 'Laptops',
            'amount': '5000.00',
            'payment_method': 'cash',
        }
        data.update(kw)
        return data

    def _expense(self, **kw):
        defaults = dict(
            category=self.category, expense_date=timezone.now().date(),
            description='Existing', subtotal=Decimal('5000.00'),
            tax_amount_field=Decimal('0.00'), total_amount=Decimal('5000.00'),
            amount=Decimal('5000.00'), payment_method='cash',
            branch=self.branch, owner=self.user, created_by=self.user,
        )
        defaults.update(kw)
        return Expense.objects.create(**defaults)

    # -- create ------------------------------------------------------------
    def test_client_supplied_approval_fields_are_ignored_on_create(self):
        ser = ExpenseSerializer(
            data=self._payload(approved=True, status='approved', requires_approval=False),
            context=self.context,
        )
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertNotIn('approved', ser.validated_data)
        self.assertNotIn('status', ser.validated_data)
        # requires_approval is decided server-side from the category/threshold
        self.assertTrue(ser.validated_data['requires_approval'])

        expense = ser.save(owner=self.user)
        expense.refresh_from_db()
        self.assertEqual(expense.status, 'draft')
        self.assertFalse(expense.approved)
        self.assertTrue(expense.requires_approval)
        self.assertIsNone(expense.approved_by)

    # -- edit --------------------------------------------------------------
    def test_editing_approved_expense_is_rejected(self):
        expense = self._expense(status='approved', approved=True, requires_approval=True)
        ser = ExpenseSerializer(
            expense, data={'description': 'changed'}, partial=True, context=self.context,
        )
        self.assertFalse(ser.is_valid())
        self.assertIn('can no longer be edited', str(ser.errors))

    def test_editing_posted_expense_is_rejected(self):
        expense = self._expense(status='draft', is_posted=True)
        ser = ExpenseSerializer(
            expense, data={'description': 'changed'}, partial=True, context=self.context,
        )
        self.assertFalse(ser.is_valid())

    def test_editing_submitted_expense_resets_approval(self):
        expense = self._expense(status='submitted', approved=True, requires_approval=True)
        ser = ExpenseSerializer(
            expense, data={'description': 'changed'}, partial=True, context=self.context,
        )
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertIs(ser.validated_data.get('approved'), False)
        ser.save()
        expense.refresh_from_db()
        self.assertFalse(expense.approved)
        self.assertEqual(expense.description, 'changed')

    def test_status_cannot_be_written_on_edit(self):
        expense = self._expense(status='draft')
        ser = ExpenseSerializer(
            expense, data={'status': 'approved', 'approved': True}, partial=True,
            context=self.context,
        )
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertNotIn('status', ser.validated_data)
        self.assertNotIn('approved', ser.validated_data)


class ExpenseApproveSerializerTests(SimpleTestCase):
    def _expense(self, **kw):
        defaults = dict(status='submitted', approved=False, requires_approval=True, created_by_id=1)
        defaults.update(kw)
        return SimpleNamespace(**defaults)

    def _ser(self, expense, user_pk):
        return ExpenseApproveSerializer(
            data={}, context={'expense': expense, 'request': SimpleNamespace(user=SimpleNamespace(pk=user_pk))},
        )

    def test_creator_cannot_approve_own_expense(self):
        ser = self._ser(self._expense(created_by_id=7), user_pk=7)
        self.assertFalse(ser.is_valid())
        self.assertIn('cannot approve an expense you raised', str(ser.errors))

    def test_other_user_can_approve(self):
        ser = self._ser(self._expense(created_by_id=7), user_pk=8)
        self.assertTrue(ser.is_valid(), ser.errors)


class ExpensePostSerializerTests(SimpleTestCase):
    def _ser(self, **kw):
        defaults = dict(is_posted=False, requires_approval=True, approved=False, status='draft')
        defaults.update(kw)
        return ExpensePostSerializer(data={}, context={'expense': SimpleNamespace(**defaults)})

    def test_requires_approval_but_not_approved_is_rejected(self):
        ser = self._ser(status='draft', approved=False)
        self.assertFalse(ser.is_valid())
        self.assertIn('must be approved before posting', str(ser.errors))

    def test_status_approved_but_flag_not_set_is_rejected(self):
        ser = self._ser(status='approved', approved=False)
        self.assertFalse(ser.is_valid())

    def test_approved_expense_can_be_posted(self):
        ser = self._ser(status='approved', approved=True)
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_already_posted_is_rejected(self):
        ser = self._ser(is_posted=True, status='approved', approved=True)
        self.assertFalse(ser.is_valid())

    def test_no_approval_required_draft_can_be_posted(self):
        ser = self._ser(requires_approval=False, status='draft')
        self.assertTrue(ser.is_valid(), ser.errors)
