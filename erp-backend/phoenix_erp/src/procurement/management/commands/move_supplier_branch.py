"""
Move a supplier that was created in the wrong branch to the branch it
belongs to.

Before the supplier screen booked new suppliers in the *acting* branch (the
branch switcher), it booked them in the creator's HOME branch. A director
working in e.g. Ibafo therefore created suppliers that only show up in their
home branch, and the Ibafo supplier pickers (asset purchase, PO, ...) never
list them.

Only a supplier with no activity yet can be moved: no postings on its
subledger account, no payables, and no documents (POs, GRNs, quotes, returns,
asset purchases, ...) pointing at it. Its empty auto-created subledger account
is soft-deleted and a fresh one is provisioned in the target branch, so every
journal entry stays inside one branch. A supplier that already has activity
is refused: create it again in the right branch instead.

Usage:
    python manage.py move_supplier_branch --supplier-code SUP-20261207-1234 --to-branch Ibafo
    python manage.py move_supplier_branch --supplier-code SUP-20261207-1234 --to-branch Ibafo --apply
    python manage.py move_supplier_branch --list-branch HQ   # list suppliers in a branch
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = "Move an unused supplier (created in the wrong branch) to the branch it belongs to"

    def add_arguments(self, parser):
        parser.add_argument('--supplier-code')
        parser.add_argument('--to-branch', help='Target branch id, code or name.')
        parser.add_argument(
            '--list-branch',
            help='Just list the suppliers in this branch (id, code or name) and exit.',
        )
        parser.add_argument(
            '--apply', action='store_true',
            help='Actually make the change (default is dry-run).',
        )

    @staticmethod
    def _find_branch(value):
        from branches.models import Branch
        from django.db.models import Q

        q = Q(name__iexact=value)
        if hasattr(Branch, 'code'):
            q |= Q(code__iexact=value)
        if str(value).isdigit():
            q |= Q(pk=int(value))
        matches = list(Branch.objects.filter(q, is_deleted=False))
        if not matches:
            raise CommandError(f"No branch matches {value!r}")
        if len(matches) > 1:
            raise CommandError(
                f"{value!r} matches several branches: "
                + ", ".join(f"{b.pk} ({b.name})" for b in matches)
                + ". Pass the id instead."
            )
        return matches[0]

    @staticmethod
    def _references(supplier):
        """Every non-deleted row that points at this supplier, by model."""
        refs = []
        for rel in supplier._meta.related_objects:
            if rel.one_to_one or not (rel.one_to_many or rel.many_to_many):
                continue
            model = rel.related_model
            manager = getattr(model, 'all_objects', None) or model._default_manager
            qs = manager.filter(**{rel.field.name: supplier})
            if any(f.name == 'is_deleted' for f in model._meta.get_fields()):
                qs = qs.filter(is_deleted=False)
            count = qs.count()
            if count:
                refs.append((model._meta.label, count))
        return refs

    def handle(self, *args, **options):
        from accounts.models import Account
        from accounts.utils.account_creation import get_or_create_supplier_payable_account
        from django.contrib.contenttypes.models import ContentType
        from liabilities.models import AccountsPayable
        from procurement.models import Supplier
        from transactions.models import TransactionEntry

        if options['list_branch']:
            branch = self._find_branch(options['list_branch'])
            rows = Supplier.objects.filter(branch=branch, is_deleted=False).order_by('name')
            self.stdout.write(f"Suppliers in {branch.name} (id={branch.pk}):")
            for s in rows:
                self.stdout.write(f"  {s.supplier_code}  {s.name}  (created {s.created_at:%Y-%m-%d} by {s.owner})")
            return

        if not options['supplier_code'] or not options['to_branch']:
            raise CommandError("--supplier-code and --to-branch are required (or use --list-branch).")

        apply_changes = options['apply']
        supplier = Supplier.objects.filter(
            supplier_code=options['supplier_code'], is_deleted=False,
        ).first()
        if not supplier:
            raise CommandError(f"No supplier with supplier_code={options['supplier_code']!r}")

        target = self._find_branch(options['to_branch'])
        if supplier.branch_id == target.pk:
            # Already moved (e.g. in Django admin): make sure its subledger
            # account followed it.
            account = supplier.account
            if account is None or account.branch_id == target.pk:
                self.stdout.write(self.style.SUCCESS(f"{supplier.supplier_code} is already in {target.name}."))
                return
            self.stdout.write(
                f"{'[DRY-RUN] ' if not apply_changes else ''}{supplier.supplier_code} is in {target.name} "
                f"but its account {account.code} is still in {account.branch.name}; re-homing it."
            )
            if not apply_changes:
                self.stdout.write("Re-run with --apply to make this change.")
                return
            new_account = get_or_create_supplier_payable_account(supplier, supplier.owner, target)
            if new_account.branch_id != target.pk:
                raise CommandError(
                    f"Account {account.code} already has postings, so it cannot be moved. "
                    f"Register the supplier again in {target.name}."
                )
            self.stdout.write(self.style.SUCCESS(f"New subledger account {new_account.code} in {target.name}."))
            return
        target_tenant = getattr(target, 'tenant_id', None)
        if supplier.tenant_id and target_tenant and supplier.tenant_id != target_tenant:
            raise CommandError("Target branch belongs to another tenant.")

        if Supplier.objects.filter(
            branch=target, supplier_code=supplier.supplier_code, owner=supplier.owner,
        ).exclude(pk=supplier.pk).exists():
            raise CommandError(f"{target.name} already has a supplier with code {supplier.supplier_code}.")

        # ── Refuse anything that already has activity ────────────────────────
        problems = []
        old_account = supplier.account
        if old_account is not None:
            lines = TransactionEntry.objects.filter(account=old_account).count()
            if lines:
                problems.append(f"{lines} journal line(s) on its account {old_account.code}")
            if Supplier.objects.filter(account=old_account).exclude(pk=supplier.pk).exists():
                problems.append(f"its account {old_account.code} is shared with another supplier")
            if not old_account.is_system_account:
                problems.append(f"its account {old_account.code} is a manually linked (legacy) account")
        supplier_ct = ContentType.objects.get_for_model(Supplier)
        aps = AccountsPayable.objects.filter(
            content_type=supplier_ct, object_id=str(supplier.pk), is_deleted=False,
        ).count()
        if aps:
            problems.append(f"{aps} accounts payable record(s)")
        for label, count in self._references(supplier):
            problems.append(f"{count} {label} record(s)")

        self.stdout.write(
            f"{'[DRY-RUN] ' if not apply_changes else ''}"
            f"Move {supplier.supplier_code} - {supplier.name}: "
            f"{supplier.branch.name if supplier.branch else '(no branch)'} -> {target.name}"
        )
        if problems:
            raise CommandError(
                "Supplier already has activity, so it cannot be moved:\n  - "
                + "\n  - ".join(problems)
                + "\nCreate the supplier again while acting in the target branch instead."
            )
        if old_account is not None:
            self.stdout.write(f"  - would retire empty subledger account {old_account.code} ({old_account.name})")
        self.stdout.write(f"  - would provision a new subledger account in {target.name}")

        if not apply_changes:
            self.stdout.write("Re-run with --apply to make this change.")
            return

        with transaction.atomic():
            if old_account is not None:
                Account.objects.filter(pk=old_account.pk).update(is_deleted=True)
            Supplier.objects.filter(pk=supplier.pk).update(branch=target, account=None)
            supplier.refresh_from_db()
            new_account = get_or_create_supplier_payable_account(
                supplier=supplier, owner=supplier.owner, branch=target,
            )

        self.stdout.write(self.style.SUCCESS(
            f"Moved {supplier.supplier_code} to {target.name}; "
            f"new subledger account {new_account.code}."
        ))
