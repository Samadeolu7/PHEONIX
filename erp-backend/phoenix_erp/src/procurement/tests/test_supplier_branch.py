"""
A supplier and its dedicated payables subledger account must live in the same
branch. Moving a supplier to another branch (Django admin or
move_supplier_branch) must take an unused account with it, and must never
move an account that already has postings.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from accounts.models import Account
from accounts.utils.account_creation import get_or_create_supplier_payable_account
from branches.models import Branch
from procurement.models import Supplier

User = get_user_model()


class SupplierBranchMoveTest(TestCase):
    def setUp(self):
        from users.models import Tenant
        from common.managers import set_current_tenant

        self.tenant = Tenant.objects.create(name='Supplier Branch Org', slug='supbranchorg')
        set_current_tenant(self.tenant)
        self.home = Branch.objects.create(name='Head Office', code='SBHO', tenant=self.tenant)
        self.ibafo = Branch.objects.create(name='Ibafo', code='SBIB', tenant=self.tenant)
        self.user = User.objects.create_user(
            username='director1', email='d@example.com', password='x', tenant=self.tenant,
        )
        self.user.branch = self.home
        self.user.save()
        self.supplier = Supplier.objects.create(
            supplier_code='SUP-TEST-0001', name='Acme Ltd', owner=self.user,
            branch=self.home, tenant=self.tenant,
        )
        self.supplier.refresh_from_db()

    def _move_in_admin(self):
        # What changing the branch field in Django admin does to the row.
        Supplier.objects.filter(pk=self.supplier.pk).update(branch=self.ibafo)
        self.supplier.refresh_from_db()

    def test_unused_account_follows_supplier(self):
        old = self.supplier.account
        self.assertEqual(old.branch_id, self.home.id)

        self._move_in_admin()
        new = get_or_create_supplier_payable_account(self.supplier, self.user, self.ibafo)

        self.assertEqual(new.branch_id, self.ibafo.id)
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.account_id, new.id)
        self.assertTrue(Account.all_objects.get(pk=old.pk).is_deleted)

    def test_used_account_is_not_moved(self):
        from transactions.models import Transaction, TransactionEntry, TransactionSeries

        old = self.supplier.account
        other = Account.objects.create(
            code='9999', name='Other', account_type='LIABILITY', account_level='CHILD',
            parent=old.parent,
            branch=self.home, tenant=self.tenant, owner=self.user,
        )
        series, _ = TransactionSeries.objects.get_or_create(code='TEST', defaults={'description': 't'})
        je = Transaction.objects.create(
            series=series, description='t', branch=self.home, owner=self.user, tenant=self.tenant,
        )
        TransactionEntry.objects.create(transaction=je, account=old, side=TransactionEntry.DEBIT, amount=Decimal('1'))
        TransactionEntry.objects.create(transaction=je, account=other, side=TransactionEntry.CREDIT, amount=Decimal('1'))

        self._move_in_admin()
        account = get_or_create_supplier_payable_account(self.supplier, self.user, self.ibafo)

        self.assertEqual(account.pk, old.pk)
        self.assertFalse(Account.all_objects.get(pk=old.pk).is_deleted)

    def test_command_moves_unused_supplier(self):
        call_command('move_supplier_branch', supplier_code='SUP-TEST-0001', to_branch='Ibafo', apply=True)
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.branch_id, self.ibafo.id)
        self.assertEqual(self.supplier.account.branch_id, self.ibafo.id)

    def test_command_repairs_supplier_already_moved_in_admin(self):
        self._move_in_admin()
        call_command('move_supplier_branch', supplier_code='SUP-TEST-0001', to_branch='Ibafo', apply=True)
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.account.branch_id, self.ibafo.id)
