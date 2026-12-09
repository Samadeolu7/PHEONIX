"""Transaction.void(): exact balance undo (type aware, parent rollup), deletion rules."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from accounts.models import Account
from branches.models import Branch
from transactions.models import Transaction, TransactionEntry, TransactionSeries
from users.models import Tenant

User = get_user_model()


class TransactionVoidTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Void Co', slug='void-co')
        self.branch = Branch.objects.create(name='HQ', code='VD1', tenant=self.tenant)
        self.user = User.objects.create_user(
            username='void_user', email='void@x.com', password='pw12345678',
            tenant=self.tenant, branch=self.branch,
        )
        self.series = TransactionSeries.objects.create(code='VJ', description='Void Journal')

        def acct(code, name, a_type, level=Account.LEVEL_CHILD, parent=None):
            return Account.objects.create(
                code=code, name=name, account_type=a_type, account_level=level, parent=parent,
                owner=self.user, branch=self.branch, tenant=self.tenant,
            )

        self.cash_parent = acct('101', 'Cash Parent', Account.ASSET, Account.LEVEL_PARENT)
        self.cash = acct('101-001', 'Cash', Account.ASSET, parent=self.cash_parent)
        self.sav_parent = acct('201', 'Savings Parent', Account.SAVINGS, Account.LEVEL_PARENT)
        self.savings = acct('201-001', 'Member Savings', Account.SAVINGS, parent=self.sav_parent)
        self.inc_parent = acct('401', 'Income Parent', Account.INCOME, Account.LEVEL_PARENT)
        self.income = acct('401-001', 'Fees', Account.INCOME, parent=self.inc_parent)

    def _balances(self):
        return {
            a.code: Account.objects.all_tenants().get(pk=a.pk).balance
            for a in (self.cash_parent, self.cash, self.sav_parent, self.savings,
                      self.inc_parent, self.income)
        }

    def _txn(self, credit_account, amount='1000.00'):
        txn = Transaction.objects.create(
            series=self.series, description='Void test', owner=self.user,
            branch=self.branch, tenant=self.tenant,
        )
        TransactionEntry.objects.create(
            transaction=txn, account=self.cash, side=TransactionEntry.DEBIT, amount=Decimal(amount))
        TransactionEntry.objects.create(
            transaction=txn, account=credit_account, side=TransactionEntry.CREDIT, amount=Decimal(amount))
        return txn

    def _assert_void_restores(self, credit_account):
        before = self._balances()
        txn = self._txn(credit_account)
        txn.post()
        self.assertNotEqual(self._balances(), before)  # posting really moved them
        txn.refresh_from_db()
        txn.void(self.user, 'test')
        self.assertEqual(self._balances(), before)
        txn.refresh_from_db()
        self.assertTrue(txn.is_reversed)
        self.assertTrue(txn.reversal_reason.startswith('VOIDED'))

    def test_void_restores_asset_and_savings_children_and_parents(self):
        self._assert_void_restores(self.savings)

    def test_void_restores_asset_and_income_children_and_parents(self):
        self._assert_void_restores(self.income)

    def test_void_of_posted_but_unapproved_transaction_restores_not_deletes(self):
        before = self._balances()
        txn = self._txn(self.income)
        # Entries posted individually: balances move but txn.approved stays False.
        for entry in txn.entries.all():
            entry.post()
        txn.refresh_from_db()
        self.assertFalse(txn.approved)
        self.assertNotEqual(self._balances(), before)

        txn.void(self.user, 'test')

        self.assertEqual(self._balances(), before)
        stored = Transaction.objects.get(pk=txn.pk)
        self.assertTrue(stored.is_reversed)

    def test_void_without_posted_entries_deletes_transaction(self):
        before = self._balances()
        txn = self._txn(self.income)
        txn.void(self.user, 'never posted')
        self.assertFalse(Transaction.objects.filter(pk=txn.pk).exists())
        self.assertEqual(self._balances(), before)

    def test_cannot_void_twice(self):
        txn = self._txn(self.income)
        txn.post()
        txn.refresh_from_db()
        txn.void(self.user, 'once')
        txn.refresh_from_db()
        with self.assertRaises(ValidationError):
            txn.void(self.user, 'twice')

    def test_interbranch_leg_cannot_be_voided_directly(self):
        main = self._txn(self.income)
        leg = Transaction.objects.create(
            series=self.series, description='Leg', owner=self.user,
            branch=self.branch, tenant=self.tenant, interbranch_parent=main,
        )
        with self.assertRaises(ValidationError):
            leg.void(self.user, 'direct')
        self.assertTrue(Transaction.objects.filter(pk=leg.pk).exists())

    def test_voiding_main_transaction_voids_its_legs(self):
        main = self._txn(self.income)
        leg = Transaction.objects.create(
            series=self.series, description='Leg', owner=self.user,
            branch=self.branch, tenant=self.tenant, interbranch_parent=main,
        )
        main.void(self.user, 'main')  # nothing posted anywhere -> both deleted
        self.assertFalse(Transaction.objects.filter(pk=main.pk).exists())
        self.assertFalse(Transaction.objects.filter(pk=leg.pk).exists())
