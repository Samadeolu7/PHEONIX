import calendar
import logging
from cash_management.services.cash_custody import acting_branch as cash_acting_branch
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

from rest_framework import permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response

from common.views import ScopedModelViewSet, resolve_effective_branch, is_elevated_user
from common.serializers import IsTenantUser

from .models import (
    SavingsAccount,
    SavingsGoal,
    ContributionSchedule,
    SmartSavingsAccount,
    SmartSavingsEvent,
    CompulsorySavingsPolicy,
    SavingsWithdrawalRequest,
    WithdrawalApprovalStep,
)
from .serializers import (
    SavingsAccountSerializer,
    ContributionScheduleSerializer,
    SmartSavingsAccountSerializer,
    SmartSavingsEventSerializer,
    CompulsorySavingsPolicySerializer,
    SavingsGoalSerializer,
    SavingsWithdrawalRequestSerializer,
    WithdrawalApprovalActionSerializer,
    WithdrawalApprovalStepSerializer,
    WithdrawalRejectionSerializer,
)
from .services import (
    initiate_withdrawal,
    process_withdrawal_approval,
    disburse_withdrawal,
    reject_withdrawal_disbursement,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _generate_month_schedule(savings_account, year, month):
    """
    Generate ContributionSchedule rows for *year/month* based on the account's
    product contribution_cycle and contribution_day_of_week.

    Returns a list of created ContributionSchedule objects.
    Existing rows for the same account/date are skipped (idempotent).
    """
    cycle = savings_account.product.contribution_cycle
    amount = savings_account.effective_contribution_amount or Decimal('0.00')
    if not cycle or amount <= 0:
        return []

    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])

    if cycle == 'daily':
        dates = [
            first + timedelta(days=i)
            for i in range((last - first).days + 1)
            if (first + timedelta(days=i)).weekday() < 5  # Mon–Fri only
        ]
    elif cycle == 'weekly':
        target_dow = savings_account.contribution_day_of_week
        if target_dow is None:
            target_dow = 0  # default to Monday
        current = first
        dates = []
        while current <= last:
            if current.weekday() == target_dow:
                dates.append(current)
            current += timedelta(days=1)
    elif cycle == 'monthly':
        # One contribution per month on the account's opening day (clamped to month end)
        open_day = min(savings_account.opened_on.day, last.day)
        dates = [date(year, month, open_day)]
    else:
        dates = []

    branch = savings_account.branch
    owner = savings_account.owner

    existing = set(
        ContributionSchedule.objects.filter(
            savings_account=savings_account,
            expected_date__year=year,
            expected_date__month=month,
        ).values_list('expected_date', flat=True)
    )

    to_create = [
        ContributionSchedule(
            savings_account=savings_account,
            expected_date=d,
            expected_amount=amount,
            status=ContributionSchedule.PENDING,
            branch=branch,
            owner=owner,
        )
        for d in dates
        if d not in existing
    ]

    ContributionSchedule.objects.bulk_create(to_create, ignore_conflicts=True)
    return to_create


# ---------------------------------------------------------------------------
# ViewSets
# ---------------------------------------------------------------------------


logger = logging.getLogger(__name__)

class SavingsAccountViewSet(ScopedModelViewSet):
    permission_module = 'savings'
    permission_page = 'savings-accounts'
    queryset = SavingsAccount.objects.select_related(
        'client', 'product', 'account'
    ).prefetch_related('smart_account')
    serializer_class = SavingsAccountSerializer
    officer_client_lookup = 'client__assigned_officer'
    officer_group_lookup = 'client__group__assigned_officer'
    officer_group_members_lookup = 'client__group__member_officers'

    def perform_create(self, serializer):
        """
        Open a savings account in the CLIENT's branch, with its own child GL
        account under 2140 (Customer Savings Deposits) — the same way the
        automatic Regular Savings account is opened for new clients
        (savings/signals.py). The serializer has no 'account' field, so
        without this every manual "open savings account" failed on the
        required GL account link.
        """
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from accounts.models import Account

        user, branch, tenant = self._resolve_create_scope()
        client = serializer.validated_data['client']
        branch = client.branch or branch
        tenant = client.tenant or tenant
        # Savings products are cloned per branch; open the account on the
        # client's branch's copy (its rates, rules and GL setup).
        from common.views import branch_copy_of
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            product = branch_copy_of(serializer.validated_data['product'], branch)
        except DjangoValidationError as exc:
            raise DRFValidationError({'product': exc.messages})
        serializer.validated_data['product'] = product

        if SavingsAccount.objects.filter(
            client=client, product=product,
        ).exclude(status='closed').exists():
            raise DRFValidationError(
                {'product': 'This client already has an open savings account for this product.'}
            )

        with transaction.atomic():
            try:
                gl_account = Account.create_with_parent(
                    parent_code='2140',
                    child_data={
                        'name': f'Savings – {client.full_name}',
                        'allow_manual_entries': True,
                        'owner': user,
                        'branch': branch,
                        'tenant': tenant,
                        'created_by': user,
                    },
                )
            except Account.DoesNotExist:
                raise DRFValidationError({
                    'detail': (
                        f"Branch {getattr(branch, 'name', '')} has no 2140 Customer "
                        "Savings Deposits GL account to open this savings account under."
                    )
                })
            serializer.save(
                account=gl_account,
                account_number=gl_account.code,
                owner=user,
                branch=branch,
                tenant=tenant,
            )

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        client_id = params.get('client')
        cycle = params.get('cycle')
        product_id = params.get('product')
        status = params.get('status')
        smart = params.get('smart')
        search = params.get('search', '').strip()
        if client_id:
            qs = qs.filter(client_id=client_id)
        # smart=active -> in a running Smart Savings cycle; smart=none -> not in one
        if smart == 'active':
            qs = qs.filter(smart_account__is_active=True)
        elif smart == 'none':
            qs = qs.exclude(smart_account__is_active=True)
        if cycle:
            qs = qs.filter(product__contribution_cycle=cycle)
        if product_id:
            qs = qs.filter(product_id=product_id)
        if status:
            qs = qs.filter(status=status)
        if search:
            from django.db.models import Q
            qs = qs.filter(
                Q(account_number__icontains=search)
                | Q(client__first_name__icontains=search)
                | Q(client__last_name__icontains=search)
                | Q(client__client_id__icontains=search)
            )
        return qs

    @action(detail=False, methods=['post'], url_path='bulk-set-contribution-amount')
    @transaction.atomic
    def bulk_set_contribution_amount(self, request):
        """
        Set/override each client's own committed contribution amount in bulk.

        Body: {"updates": [{"id": 1, "contribution_amount": "500.00" | null}, ...]}
        Only accounts within the caller's scoped queryset (tenant/branch/
        officer visibility, same as list/retrieve) may be updated.
        """
        updates = request.data.get('updates')
        if not isinstance(updates, list) or not updates:
            return Response(
                {'detail': "'updates' must be a non-empty list of {id, contribution_amount}."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        by_id = {}
        for row in updates:
            try:
                account_id = int(row['id'])
            except (KeyError, TypeError, ValueError):
                return Response({'detail': f'Invalid account id in updates: {row!r}'}, status=400)
            raw_amount = row.get('contribution_amount')
            if raw_amount in (None, ''):
                by_id[account_id] = None
                continue
            try:
                by_id[account_id] = Decimal(str(raw_amount))
            except Exception:
                return Response(
                    {'detail': f'Invalid contribution_amount for account {account_id}: {raw_amount!r}'},
                    status=400,
                )

        accounts = list(self.get_queryset().filter(id__in=by_id.keys()))
        found_ids = {a.id for a in accounts}
        missing_ids = set(by_id.keys()) - found_ids
        if missing_ids:
            return Response(
                {'detail': f'Account(s) not found or not accessible: {sorted(missing_ids)}'},
                status=status.HTTP_404_NOT_FOUND,
            )

        for account in accounts:
            account.contribution_amount = by_id[account.id]
        SavingsAccount.objects.bulk_update(accounts, ['contribution_amount'])

        return Response({'updated': len(accounts)}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='generate-schedule')
    def generate_schedule(self, request, pk=None):
        """
        Generate ContributionSchedule rows for the current month
        (or ?year=YYYY&month=MM).
        """
        account = self.get_object()
        today = timezone.localdate()
        try:
            year = int(request.query_params.get('year', today.year))
            month = int(request.query_params.get('month', today.month))
        except ValueError:
            return Response({'detail': 'Invalid year/month.'}, status=400)

        created = _generate_month_schedule(account, year, month)
        return Response(
            {'created': len(created), 'year': year, 'month': month},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=['get'], url_path='schedule')
    def schedule(self, request, pk=None):
        """Return the contribution schedule for this account."""
        account = self.get_object()
        today = timezone.localdate()
        try:
            year = int(request.query_params.get('year', today.year))
            month = int(request.query_params.get('month', today.month))
        except ValueError:
            return Response({'detail': 'Invalid year/month.'}, status=400)

        qs = ContributionSchedule.objects.filter(
            savings_account=account,
            expected_date__year=year,
            expected_date__month=month,
        ).order_by('expected_date')
        serializer = ContributionScheduleSerializer(qs, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='toggle-smart-savings')
    @transaction.atomic
    def toggle_smart_savings(self, request, pk=None):
        """
        Activate or deactivate Smart Savings.
        Body: {"action": "activate"} or {"action": "deactivate"}
        """
        account = self.get_object()
        action_type = request.data.get('action', 'activate')

        if action_type == 'activate':
            if account.status in ('closed', 'frozen'):
                return Response(
                    {'detail': f'Cannot enrol a {account.status} account in Smart Savings.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            existing = getattr(account, 'smart_account', None)
            if existing is not None and existing.is_active:
                # Re-activating would silently restart the cycle and lose the client's progress.
                return Response(
                    {'detail': 'This account is already in Smart Savings.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            today = timezone.localdate()
            opening_balance = account.current_balance

            smart, created = SmartSavingsAccount.objects.get_or_create(
                savings=account,
                defaults={
                    'is_active': True,
                    'start_date': today,
                    'opening_balance': opening_balance,
                },
            )
            if not created:
                smart.is_active = True
                smart.start_date = today
                smart.opening_balance = opening_balance
                smart.save(update_fields=['is_active', 'start_date', 'opening_balance'])

            return Response(
                SmartSavingsAccountSerializer(smart).data,
                status=status.HTTP_200_OK,
            )

        elif action_type == 'deactivate':
            try:
                smart = account.smart_account
                smart.is_active = False
                smart.save(update_fields=['is_active'])
                return Response({'detail': 'Smart Savings deactivated.'})
            except SavingsAccount.smart_account.RelatedObjectDoesNotExist:
                return Response(
                    {'detail': 'No Smart Savings account found.'},
                    status=status.HTTP_404_NOT_FOUND,
                )
        else:
            return Response(
                {'detail': 'action must be "activate" or "deactivate".'},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @action(detail=True, methods=['get'], url_path='smart-savings-limits')
    def smart_savings_limits(self, request, pk=None):
        """
        How much of THIS (source) account can move into Smart Savings today,
        with the breakdown of what must stay behind.
        """
        from django.core.exceptions import ValidationError
        from .smart_enrolment import check_source, max_movable_to_smart
        account = self.get_object()
        try:
            check_source(account)
            blocked = None
        except ValidationError as exc:
            blocked = exc.messages[0]
        limits = max_movable_to_smart(account)
        if blocked:
            limits['max_movable'] = Decimal('0.00')
        return Response({**{k: (str(v) if isinstance(v, Decimal) else v) for k, v in limits.items()},
                         'blocked_reason': blocked})

    @action(detail=True, methods=['post'], url_path='enrol-smart-savings')
    def enrol_smart_savings(self, request, pk=None):
        """
        Move a chosen amount from THIS account into the client's Smart Savings
        account and start a cycle today. Body: {"amount": "50000.00"}
        """
        from django.core.exceptions import ValidationError
        from .smart_enrolment import enrol_with_amount
        account = self.get_object()
        try:
            amount = Decimal(str(request.data.get('amount', '')).replace(',', ''))
        except Exception:
            return Response({'detail': 'Enter a valid amount.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            smart = enrol_with_amount(account, amount, request.user)
        except ValidationError as exc:
            return Response({'detail': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        data = SmartSavingsAccountSerializer(smart).data
        data['smart_account_id'] = smart.savings_id
        data['smart_account_number'] = smart.savings.account_number
        return Response(data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='smart-savers')
    def smart_savers(self, request):
        """
        Every account that has Smart Savings (active or not), within the caller's usual scope.
        Query: ?cycle_state=active|inactive|matured  &search=... (not 'status': that filters the account itself)
        """
        from decimal import Decimal
        from .models import (
            SMART_SAVINGS_CYCLE_MONTHS, SMART_SAVINGS_INTEREST_RATE, SavingsWithdrawalRequest,
        )

        today = timezone.localdate()
        qs = self.filter_queryset(self.get_queryset()).filter(smart_account__isnull=False).select_related(
            'smart_account', 'client', 'product', 'product__savings_product_config', 'branch')

        wanted = request.query_params.get('cycle_state')
        if wanted == 'active':
            qs = qs.filter(smart_account__is_active=True)
        elif wanted == 'inactive':
            qs = qs.filter(smart_account__is_active=False)

        open_statuses = (SavingsWithdrawalRequest.STATUS_PENDING, SavingsWithdrawalRequest.STATUS_PARTIAL,
                         SavingsWithdrawalRequest.STATUS_APPROVED)
        open_by_account = {}
        for wr in SavingsWithdrawalRequest.objects.filter(savings_account__in=qs, status__in=open_statuses):
            open_by_account.setdefault(wr.savings_account_id, []).append(wr)

        rows = []
        for acct in qs:
            smart = acct.smart_account
            cfg = getattr(acct.product, 'savings_product_config', None)
            maturity = smart.maturity_date
            matured = smart.is_active and today >= maturity
            if wanted == 'matured' and not matured:
                continue
            opening = smart.opening_balance or Decimal('0.00')
            pending = open_by_account.get(acct.id, [])
            rows.append({
                'id': acct.id,
                'smart_id': smart.id,
                'account_number': acct.account_number,
                'client': acct.client_id,
                'client_name': acct.client.full_name,
                'client_phone': getattr(acct.client, 'phone_primary', None),
                'branch': acct.branch_id,
                'branch_name': acct.branch.name if acct.branch else None,
                'balance': acct.current_balance,
                'is_active': smart.is_active,
                'start_date': smart.start_date,
                'maturity_date': maturity,
                'days_to_maturity': (maturity - today).days,
                'matured': matured,
                'opening_balance': opening,
                'expected_interest': (opening * SMART_SAVINGS_INTEREST_RATE).quantize(Decimal('0.01')),
                'last_interest_date': smart.last_interest_date,
                'penalty_rate': cfg.cycle_break_penalty_rate if cfg and cfg.has_savings_cycle else None,
                'open_withdrawals': len(pending),
                'open_withdrawal_amount': sum((w.amount for w in pending), Decimal('0.00')),
                'earliest_payout_due': min((w.payout_due_date for w in pending if w.payout_due_date), default=None),
            })
        rows.sort(key=lambda r: (not r['is_active'], r['maturity_date']))
        return Response({
            'cycle_months': SMART_SAVINGS_CYCLE_MONTHS,
            'interest_rate_pct': SMART_SAVINGS_INTEREST_RATE * 100,
            'results': rows,
        })

    @action(detail=True, methods=['get'], url_path='smart-savings')
    def smart_savings_detail(self, request, pk=None):
        """Return Smart Savings details for this account."""
        account = self.get_object()
        try:
            smart = account.smart_account
        except SavingsAccount.smart_account.RelatedObjectDoesNotExist:
            return Response(
                {'detail': 'No Smart Savings account found.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(SmartSavingsAccountSerializer(smart).data)

    @action(detail=True, methods=['post'], url_path='deposit')
    @transaction.atomic
    def deposit(self, request, pk=None):
        """
        Record a direct deposit to a savings account.
        Body: {amount, description, payment_date (optional), payment_method ('cash'|'bank',
        default 'cash'), cashier_account_id (optional, cash only),
        bank_account_id (required when payment_method='bank')}
        """
        from decimal import Decimal
        account = self.get_object()
        if account.status != 'active':
            return Response({'detail': 'Account is not active.'}, status=status.HTTP_400_BAD_REQUEST)

        amount_raw = request.data.get('amount')
        if not amount_raw:
            return Response({'detail': 'amount is required.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            amount = Decimal(str(amount_raw))
        except Exception:
            return Response({'detail': 'Invalid amount.'}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= 0:
            return Response({'detail': 'Amount must be positive.'}, status=status.HTTP_400_BAD_REQUEST)

        payment_method = request.data.get('payment_method', 'cash')
        bank_account_id = request.data.get('bank_account_id') or request.data.get('bank_account')
        cashier_account_id = request.data.get('cashier_account_id')
        from cash_management.services.payment_routing import PaymentRoutingService
        from django.core.exceptions import ValidationError
        try:
            if payment_method == 'bank':
                if not bank_account_id:
                    return Response(
                        {'detail': 'bank_account_id is required for bank deposits.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                cashier_account = PaymentRoutingService.resolve_bank_gl_account(bank_account_id, branch=account.branch)
            else:
                cashier_account = PaymentRoutingService.resolve_cashier_gl_account(
                    request.user, acting_branch=cash_acting_branch(request),
                    owner=account.owner,
                    branch=account.branch,
                    cashier_account_id=cashier_account_id,
                )
        except ValidationError as exc:
            return Response(
                {'detail': str(exc.message if hasattr(exc, 'message') else exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        description = request.data.get('description', 'Deposit')
        # Frontend callers (SavingsDepositPage, ThriftMultiDayPage, GroupCombinedReceiptPage,
        # CombinedReceiptPage) all send the deposit date as `date`, not `payment_date` —
        # accept both so backdated deposits actually land on the entered date.
        payment_date_raw = request.data.get('payment_date') or request.data.get('date')
        deposit_date = None
        if payment_date_raw:
            from datetime import date as dt_date
            try:
                deposit_date = dt_date.fromisoformat(str(payment_date_raw))
            except ValueError:
                pass

        # First-deposit-as-income check: if this is the first deposit of the
        # calendar month on a daily-contribution product configured to treat
        # the first payment as income, the full amount goes to the income GL
        # and the savings balance is NOT credited. Mirrors the check applied
        # in ContributionScheduleViewSet.mark_paid so this generic endpoint
        # can't be used to bypass it.
        from .services import handle_first_deposit_income
        try:
            _journal, was_income = handle_first_deposit_income(
                savings_account=account,
                amount=amount,
                deposit_date=deposit_date,
                cashier_account=cashier_account,
                transacted_by=request.user,
            )

            if not was_income:
                account.deposit(
                    amount=amount,
                    description=description,
                    cashier_account=cashier_account,
                    transacted_by=request.user,
                    date=deposit_date,
                )
        except ValidationError as exc:
            return Response(
                {'detail': exc.message if hasattr(exc, 'message') else str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        account.refresh_from_db()
        return Response(SavingsAccountSerializer(account).data)

    @action(detail=True, methods=['get'], url_path='transactions')
    def transactions(self, request, pk=None):
        """
        Return posted GL journal entry lines for this savings account.
        Supports ?page=N&page_size=M for pagination.
        """
        from transactions.models import TransactionEntry, Transaction
        account = self.get_object()
        gl_account = account.account

        qs = (
            TransactionEntry.objects
            .filter(account=gl_account, transaction__approved=True)
            .select_related('transaction')
            .order_by('transaction__date', 'id')
        )

        try:
            page_size = min(int(request.query_params.get('page_size', 50)), 200)
            page = max(1, int(request.query_params.get('page', 1)))
        except (TypeError, ValueError):
            page_size, page = 50, 1

        total = qs.count()
        offset = (page - 1) * page_size
        entries = list(qs[offset: offset + page_size])

        # Compute opening balance = sum of all entries before this page
        opening = Decimal('0.00')
        if offset > 0:
            prior = qs[:offset]
            for e in prior:
                if e.side == TransactionEntry.DEBIT:
                    opening -= e.amount
                else:
                    opening += e.amount

        running_balance = opening
        rows = []
        for entry in entries:
            if entry.side == TransactionEntry.DEBIT:
                running_balance -= entry.amount
            else:
                running_balance += entry.amount
            rows.append({
                'id': entry.id,
                'transaction_id': entry.transaction_id,
                'date': entry.transaction.date,
                'reference': entry.transaction.reference_number,
                'description': entry.transaction.description,
                'debit': str(entry.amount) if entry.side == TransactionEntry.DEBIT else None,
                'credit': str(entry.amount) if entry.side == TransactionEntry.CREDIT else None,
                'balance': str(running_balance),
                # A reversed entry + its reversal always net to zero, so the UI can
                # hide both by default without disturbing the visible running balance
                # sequence — see SavingsAccountDetailPage's ledger hide/unhide toggle.
                'is_reversed': entry.transaction.is_reversed,
                'is_reversal': entry.transaction.is_reversal,
            })

        return Response({
            'count': total,
            'page': page,
            'page_size': page_size,
            'results': rows,
        })


class ContributionScheduleViewSet(ScopedModelViewSet):
    """
    Daily savings collection sheet.
    GET  /api/savings/collection/?date=YYYY-MM-DD  → schedules for that date
    GET  /api/savings/collection/?status=pending   → filter by status
    POST /api/savings/collection/{id}/mark-paid/   → record deposit
    POST /api/savings/collection/generate-for-month/ → bulk generate for a month
    """
    permission_module = 'savings'
    permission_page = 'contribution-schedules'
    officer_client_lookup = 'savings_account__client__assigned_officer'
    queryset = ContributionSchedule.objects.select_related(
        'savings_account',
        'savings_account__client',
        'savings_account__product',
        'paid_by',
    )
    serializer_class = ContributionScheduleSerializer
    http_method_names = ['get', 'post', 'head', 'options']

    def get_queryset(self):
        qs = super().get_queryset()
        date_str = self.request.query_params.get('date')
        status_filter = self.request.query_params.get('status')
        account_id = self.request.query_params.get('savings_account')
        cycle = self.request.query_params.get('cycle')

        if date_str:
            qs = qs.filter(expected_date=date_str)
        if status_filter:
            qs = qs.filter(status=status_filter)
        if account_id:
            qs = qs.filter(savings_account_id=account_id)
        if cycle:
            qs = qs.filter(savings_account__product__contribution_cycle=cycle)
        product_id = self.request.query_params.get('product')
        if product_id:
            qs = qs.filter(savings_account__product_id=product_id)

        return qs.order_by('expected_date', 'savings_account__client__last_name')

    @action(detail=True, methods=['post'], url_path='mark-paid')
    @transaction.atomic
    def mark_paid(self, request, pk=None):
        """
        Mark contribution as paid by calling SavingsAccount.deposit().
        Body: {"cashier_account_id": <int>}
        """
        try:
            from permissions.services import PermissionResolver
            effective = PermissionResolver.resolve(
                request.user, module='savings', page='contribution-schedules', action='approve',
            )
            if not effective.can_approve:
                return Response(
                    {'detail': 'You do not have permission to mark contributions as paid.'},
                    status=status.HTTP_403_FORBIDDEN,
                )
        except Exception:
            logger.exception('Permission check failed for contribution mark-paid')
            return Response(
                {'detail': 'Could not verify your permission to mark contributions as paid.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        schedule = self.get_object()
        # Lock the row: a double-click waits here, then sees PAID and stops.
        schedule = (
            ContributionSchedule.objects.select_for_update()
            .select_related('savings_account', 'savings_account__product')
            .get(pk=schedule.pk)
        )
        if schedule.status == ContributionSchedule.PAID:
            return Response(
                {'detail': 'Already paid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cashier_account_id = request.data.get('cashier_account_id')
        from cash_management.services.payment_routing import PaymentRoutingService
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            cashier_account = PaymentRoutingService.resolve_cashier_gl_account(
                request.user, acting_branch=cash_acting_branch(request),
                owner=schedule.savings_account.owner,
                branch=schedule.savings_account.branch,
                cashier_account_id=cashier_account_id,
            )
        except DjangoValidationError as exc:
            return Response(
                {'detail': str(exc.message if hasattr(exc, 'message') else exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cycle_label = (
            schedule.savings_account.product.get_contribution_cycle_display()
            if schedule.savings_account.product.contribution_cycle
            else 'Savings'
        )
        description = (
            f"{cycle_label} contribution – "
            f"{schedule.savings_account.account_number} – {schedule.expected_date}"
        )

        # First-deposit-as-income check: if this is the first deposit of the
        # calendar month on a daily-contribution product configured to treat
        # the first payment as income, the committed amount goes to the
        # income GL and the savings balance is NOT credited for that portion.
        # committed_amount is passed explicitly as this schedule row's own
        # expected_amount — deposit_date is "today" (when marked paid), which
        # may differ from schedule.expected_date for a backdated/late
        # contribution, so the service's own date-based auto-lookup could
        # otherwise resolve a different (wrong) schedule row.
        from .services import handle_first_deposit_income
        journal, was_income = handle_first_deposit_income(
            savings_account=schedule.savings_account,
            amount=schedule.expected_amount,
            deposit_date=timezone.localdate(),
            cashier_account=cashier_account,
            transacted_by=request.user,
            committed_amount=schedule.expected_amount,
        )

        if not was_income:
            # Normal deposit path
            journal = schedule.savings_account.deposit(
                amount=schedule.expected_amount,
                description=description,
                cashier_account=cashier_account,
                transacted_by=request.user,
            )

        schedule.status = ContributionSchedule.PAID
        schedule.paid_on = timezone.localdate()
        schedule.paid_by = request.user
        schedule.savings_transaction = journal
        schedule.save(
            update_fields=['status', 'paid_on', 'paid_by', 'savings_transaction']
        )

        return Response(
            ContributionScheduleSerializer(schedule).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['post'], url_path='generate-for-month')
    @transaction.atomic
    def generate_for_month(self, request):
        """
        Bulk-generate schedules for all active accounts.
        Body: {"year": 2026, "month": 6}  (defaults to current month)
        """
        today = timezone.localdate()
        try:
            year = int(request.data.get('year', today.year))
            month = int(request.data.get('month', today.month))
        except ValueError:
            return Response({'detail': 'Invalid year/month.'}, status=400)

        accounts = SavingsAccount.objects.filter(
            status='active',
            owner=request.user.owner,
        ).select_related('product')

        total = sum(
            len(_generate_month_schedule(acct, year, month))
            for acct in accounts
        )

        return Response(
            {'created': total, 'year': year, 'month': month},
            status=status.HTTP_201_CREATED if total else status.HTTP_200_OK,
        )


class CompulsorySavingsPolicyViewSet(ScopedModelViewSet):
    permission_module = 'savings'
    permission_page = 'compulsory-savings-policies'
    queryset = CompulsorySavingsPolicy.objects.all()
    serializer_class = CompulsorySavingsPolicySerializer



# ---------------------------------------------------------------------------
# Savings product configuration view
# ---------------------------------------------------------------------------

from .models import SavingsProduct, WithdrawalApprovalTier
from .serializers import (
    SavingsProductSerializer,
    WithdrawalApprovalTierSerializer,
)


class SavingsProductConfigViewSet(ScopedModelViewSet):
    """
    CRUD for SavingsProduct config records.
    One config per savings Product (one-to-one).
    GET/POST /api/savings/product-configs/
    GET/PUT/PATCH /api/savings/product-configs/{id}/
    """
    permission_module = 'products'
    permission_page = 'products'
    queryset = SavingsProduct.objects.all()
    serializer_class = SavingsProductSerializer
    permission_classes = [permissions.IsAuthenticated, IsTenantUser]

    def get_queryset(self):
        """
        Deliberately bypasses ScopedModelViewSet's default get_queryset(): its
        director-branch-switcher override (X-Branch-ID) strictly filters to
        one exact branch with no allowance for tenant-wide records. A savings
        product's contribution/income-sweep config is a per-product setting,
        not something that should vary — or disappear — based on which branch
        a director currently has selected in the switcher. Whatever branch it
        happened to be created under (branch selection is still required at
        create time by the base ViewSet), it must stay visible afterwards
        regardless of switcher state, or a save "appears to revert" the next
        time the page loads under a different branch selection.
        """
        user = self.request.user
        if getattr(user, 'is_system_admin', False):
            qs = SavingsProduct.objects.all_tenants()
        else:
            qs = SavingsProduct.objects.for_user(user)
        product_id = self.request.query_params.get('product')
        if product_id:
            qs = qs.filter(product_id=product_id)
        return qs

    def create(self, request, *args, **kwargs):
        """
        Upsert on 'product': config is one-to-one with a Product, so a second
        POST for the same product (e.g. a client that didn't know a config
        row already existed — stale UI state, race between tabs, etc.) should
        update that row instead of failing on the unique constraint. Avoids a
        confusing raw "already exists" error for what the user experiences as
        just "save my configuration".
        """
        product_id = request.data.get('product')
        existing = self.get_queryset().filter(product_id=product_id).first() if product_id else None
        if existing:
            serializer = self.get_serializer(existing, data=request.data, partial=False)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data, status=status.HTTP_200_OK)
        return super().create(request, *args, **kwargs)


class WithdrawalApprovalTierViewSet(ScopedModelViewSet):
    """
    Global (per-tenant) approval tier configuration.
    Admin-only write access.
    GET/POST /api/savings/withdrawal-tiers/
    """
    permission_module = 'savings'
    permission_page = 'savings-withdrawals'
    queryset = WithdrawalApprovalTier.objects.all()
    serializer_class = WithdrawalApprovalTierSerializer
    permission_classes = [permissions.IsAuthenticated, IsTenantUser]

    def get_queryset(self):
        qs = WithdrawalApprovalTier.objects.filter(
            owner=self.request.user
        ).order_by('order')
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
        return qs

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


def _resolve_withdrawal_request_branch(request):
    """
    Branch to scope SavingsWithdrawalRequest queries to.

    Extends resolve_effective_branch() to also treat a non-elevated user who
    holds the 'savings.view_all_branches' Django permission as an elevated
    user for this purpose: historically such a user saw every branch
    unconditionally and the topbar branch-switcher had no effect on them at
    all. That "sees everything" capability is preserved here, but now the
    X-Branch-ID header (when set) narrows it down to one branch — same as
    it does for directors/owners/global-scope roles — instead of being
    ignored outright.

    Everyone else (no view_all_branches permission, not otherwise elevated)
    is scoped exactly like resolve_effective_branch() scopes them everywhere
    else in the app (own branch, honoring an active temporary branch grant).
    """
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False):
        return None

    if is_elevated_user(user) or user.has_perm('savings.view_all_branches'):
        header_val = request.META.get('HTTP_X_BRANCH_ID', '').strip()
        if not header_val:
            return None  # tenant-wide / all branches
        try:
            from branches.models import Branch
            tenant = getattr(user, 'tenant', None)
            qs = Branch.objects.filter(pk=int(header_val), is_deleted=False)
            if tenant:
                qs = qs.filter(tenant=tenant)
            return qs.get()
        except Exception:
            return None

    return resolve_effective_branch(request)


class SavingsWithdrawalRequestViewSet(ScopedModelViewSet):
    """
    Withdrawal request management.

    POST  /api/savings/withdrawals/                    — initiate a new request
    GET   /api/savings/withdrawals/                    — list (branch-scoped; directors see all)
    GET   /api/savings/withdrawals/pending/            — steps pending MY approval
    GET   /api/savings/withdrawals/pending-disburse/   — fully approved, awaiting disburse
    POST  /api/savings/withdrawals/{id}/approve-step/  — approve/reject a step
    POST  /api/savings/withdrawals/{id}/disburse/      — release funds (3rd maker-checker role)
    POST  /api/savings/withdrawals/{id}/reject-disburse/ — refuse a fully-approved request (3rd maker-checker role)
    POST  /api/savings/withdrawals/{id}/cancel/        — cancel (before approvals)
    """
    permission_module = 'savings'
    permission_page = 'savings-withdrawals'
    officer_client_lookup = 'savings_account__client__assigned_officer'
    queryset = SavingsWithdrawalRequest.objects.select_related(
        'savings_account__client',
        'savings_account__product',
        'savings_account__account',   # needed for current_balance property
        'requested_by',
        'disbursed_by',
        'applied_tier',
        'cashier_account',            # needed for cashier_account_name
        'destination_bank_account__bank',
    ).prefetch_related('approval_steps')
    serializer_class = SavingsWithdrawalRequestSerializer
    permission_classes = [permissions.IsAuthenticated, IsTenantUser]
    http_method_names = ['get', 'post', 'head', 'options']

    def get_queryset(self):
        user = self.request.user

        if not is_elevated_user(user) and user.has_perm('savings.view_all_branches'):
            # ScopedModelViewSet.get_queryset() (super()) would narrow this
            # user to their own branch, since they aren't elevated by role —
            # that drops the "sees every branch" capability this specific
            # Django permission is meant to grant. Rebuild the branch
            # scoping ourselves: the same X-Branch-ID-driven narrowing
            # elevated users get via _resolve_withdrawal_request_branch,
            # tenant-wide when no header is set (preserving this
            # population's existing all-branches capability), narrowed to
            # one branch when the topbar branch-switcher sets a header.
            qs = self.__class__.queryset.all()
            if getattr(user, 'tenant', None):
                qs = qs.filter(tenant=user.tenant)
            branch = _resolve_withdrawal_request_branch(self.request)
            if branch:
                qs = qs.filter(branch=branch)
            qs = self._apply_officer_scope(qs)
        else:
            # Elevated users (director/owner/global-scope role) and
            # everyone else are already scoped correctly by
            # ScopedModelViewSet: X-Branch-ID-driven for elevated users
            # (tenant-wide with no header), own branch + active temporary
            # branch grant for everyone else.
            qs = super().get_queryset()

        # Optional filters
        params = self.request.query_params
        savings_account_id = params.get('savings_account')
        if savings_account_id:
            qs = qs.filter(savings_account_id=savings_account_id)

        req_status = params.get('status')
        if req_status:
            qs = qs.filter(status=req_status)

        return qs.order_by('-created_at')

    def create(self, request, *args, **kwargs):
        """Initiate a new withdrawal request."""
        from savings.models import SavingsAccount
        from accounts.models import Account

        data = request.data
        try:
            savings_account = SavingsAccount.objects.get(pk=data['savings_account'])
        except (SavingsAccount.DoesNotExist, KeyError):
            return Response({'detail': 'savings_account not found.'}, status=400)

        try:
            from decimal import Decimal
            amount = Decimal(str(data.get('amount', 0)))
        except Exception:
            return Response({'detail': 'Invalid amount.'}, status=400)

        cashier_account = None
        if data.get('cashier_account'):
            try:
                cashier_account = Account.objects.get(pk=data['cashier_account'])
            except Account.DoesNotExist:
                return Response({'detail': 'cashier_account not found.'}, status=400)

        destination_bank = None
        if data.get('destination_bank_account'):
            from banks.models import BankAccount
            try:
                destination_bank = BankAccount.objects.get(pk=data['destination_bank_account'])
            except Exception:
                return Response({'detail': 'destination_bank_account not found.'}, status=400)

        client_requested_on = None
        if data.get('client_requested_on'):
            from django.utils.dateparse import parse_date
            client_requested_on = parse_date(str(data['client_requested_on']))
            if client_requested_on is None:
                return Response({'detail': 'client_requested_on must be a date (YYYY-MM-DD).'}, status=400)

        try:
            wr = initiate_withdrawal(
                savings_account=savings_account,
                amount=amount,
                requested_by=request.user,
                description=data.get('description', ''),
                cashier_account=cashier_account,
                destination_bank_account=destination_bank,
                client_requested_on=client_requested_on,
            )
        except Exception as exc:
            return Response({'detail': str(exc)}, status=400)

        return Response(
            SavingsWithdrawalRequestSerializer(wr, context={'request': request}).data,
            status=201,
        )

    @action(detail=False, methods=['get'], url_path='pending')
    def pending_my_approval(self, request):
        """
        Return full withdrawal REQUEST objects where the current user has a
        pending approval step and belongs to the required role for that tier.

        IMPORTANT: We intentionally bypass the officer-scope filter
        (officer_client_lookup = 'savings_account__client__assigned_officer')
        that get_queryset() applies.  Approvers must see all branch withdrawal
        requests that match their tier/role – not just requests for clients
        assigned to them as account officers.  Maker-checker requests created
        by the current user are also excluded because self-approval is blocked.
        """
        user = request.user
        user_groups = set(user.groups.values_list('name', flat=True))

        # --- Build a scope-correct queryset WITHOUT the officer scope filter ---
        # Start from the class-level queryset (has select_related/prefetch_related
        # and the soft-delete .alive() guard from OwnerBranchManager).
        qs = self.__class__.queryset.all()

        # Apply tenant scope
        if getattr(user, 'tenant', None):
            qs = qs.filter(tenant=user.tenant)

        # Apply branch scope — honors the topbar branch-switcher's
        # X-Branch-ID header for elevated users and savings.view_all_branches
        # permission holders alike; None means tenant-wide / all branches
        # (see _resolve_withdrawal_request_branch's docstring).
        branch = _resolve_withdrawal_request_branch(request)
        if branch:
            qs = qs.filter(branch=branch)

        # Exclude requests created by this user (maker-checker: creator ≠ approver)
        qs = qs.exclude(requested_by=user)

        # Keep only in-progress requests that still have at least one pending step.
        # .distinct() is required because the approval_steps JOIN can duplicate rows.
        qs = qs.filter(
            status__in=[
                SavingsWithdrawalRequest.STATUS_PENDING,
                SavingsWithdrawalRequest.STATUS_PARTIAL,
            ],
            approval_steps__status=WithdrawalApprovalStep.STATUS_PENDING,
        ).distinct()

        eligible = []
        for wr in qs:
            # wr.approval_steps.all() uses the prefetch cache – no extra DB queries.
            steps = list(wr.approval_steps.all())

            # Skip if this user has already responded to any step on this request
            if any(
                s.approver_id == user.pk and s.status != WithdrawalApprovalStep.STATUS_PENDING
                for s in steps
            ):
                continue

            # Check tier eligibility: if a tier specifies approver_roles, the user
            # must belong to at least one of those groups.
            tier = wr.applied_tier
            allowed = set(tier.approver_roles) if tier and tier.approver_roles else set()
            if not allowed or (allowed & user_groups):
                eligible.append(wr)

        return Response(
            SavingsWithdrawalRequestSerializer(eligible, many=True, context={'request': request}).data
        )

    @action(detail=True, methods=['post'], url_path='approve-step')
    def approve_step(self, request, pk=None):
        """Approve or reject the next pending step on this withdrawal request.

        On the first step (payment_method not yet set), the body must also include:
          payment_method: 'cash' | 'bank'
          cashier_account: <account_id>  (required when payment_method='cash')
        """
        wr = self.get_object()
        serializer = WithdrawalApprovalActionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=400)

        # Find the next pending step
        step = wr.approval_steps.filter(
            status=WithdrawalApprovalStep.STATUS_PENDING
        ).order_by('step_number').first()

        if not step:
            return Response({'detail': 'No pending steps for this request.'}, status=400)

        try:
            updated_wr = process_withdrawal_approval(
                step=step,
                approver=request.user,
                approved=serializer.validated_data['approved'],
                comment=serializer.validated_data.get('comment', ''),
                payment_method=serializer.validated_data.get('payment_method'),
                cashier_account_id=serializer.validated_data.get('cashier_account'),
            )
        except Exception as exc:
            return Response({'detail': str(exc)}, status=400)

        return Response(
            SavingsWithdrawalRequestSerializer(updated_wr, context={'request': request}).data
        )

    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        """Cancel a withdrawal request (only before any approvals are given)."""
        wr = self.get_object()
        try:
            wr.cancel(request.user)
        except Exception as exc:
            return Response({'detail': str(exc)}, status=400)
        return Response(
            SavingsWithdrawalRequestSerializer(wr, context={'request': request}).data
        )

    @action(detail=False, methods=['get'], url_path='pending-disburse')
    def pending_disburse(self, request):
        """
        List fully-approved withdrawal requests waiting for a disburser (3rd person).
        """
        qs = self.get_queryset().filter(
            status=SavingsWithdrawalRequest.STATUS_APPROVED,
        )
        return Response(
            SavingsWithdrawalRequestSerializer(qs, many=True, context={'request': request}).data
        )

    @action(detail=True, methods=['post'], url_path='disburse')
    def disburse(self, request, pk=None):
        """
        Disburse a fully-approved withdrawal request.

        Cash withdrawals (payment_method='cash'):
          Cashier account was set by the Branch Manager during approval.
          Director just confirms — no additional fields required.

        Bank withdrawals (payment_method='bank'):
          Request body must include:
            destination_bank_account (int): FK of the org BankAccount to debit.
        """
        wr = self.get_object()

        destination_bank = None
        if wr.payment_method == 'bank' or request.data.get('destination_bank_account'):
            if request.data.get('destination_bank_account'):
                from banks.models import BankAccount
                try:
                    destination_bank = BankAccount.objects.get(
                        pk=request.data['destination_bank_account'],
                        tenant_id=wr.tenant_id,
                    )
                except Exception:
                    return Response(
                        {'detail': 'destination_bank_account not found.'}, status=400
                    )
            elif wr.payment_method == 'bank':
                return Response(
                    {'detail': 'A destination bank account is required for bank disbursements.'},
                    status=400,
                )

        from django.db import transaction as db_txn
        try:
            disburse_withdrawal(wr, request.user, destination_bank_account=destination_bank)
        except Exception as exc:
            # ATOMIC_REQUESTS would otherwise commit anything posted before
            # the failure (e.g. the cycle-break penalty).
            db_txn.set_rollback(True)
            msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
            return Response({'detail': msg}, status=400)
        return Response(
            SavingsWithdrawalRequestSerializer(wr, context={'request': request}).data
        )

    @action(detail=True, methods=['post'], url_path='reject-disburse')
    def reject_disburse(self, request, pk=None):
        """
        Reject a fully-approved withdrawal request instead of disbursing it.

        Subject to the same maker-checker rule as disburse: the rejecter must
        be a different person from the requester and from every approver.
        A comment explaining the rejection is required.
        """
        wr = self.get_object()
        serializer = WithdrawalRejectionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=400)

        try:
            reject_withdrawal_disbursement(
                wr, request.user, comment=serializer.validated_data['comment']
            )
        except Exception as exc:
            return Response({'detail': str(exc)}, status=400)

        return Response(
            SavingsWithdrawalRequestSerializer(wr, context={'request': request}).data
        )
