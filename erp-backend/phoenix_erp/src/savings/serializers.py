from rest_framework import serializers
from common.serializers import TenantModelSerializer

from .models import (
    SavingsAccount,
    SavingsGoal,
    ContributionSchedule,
    SmartSavingsAccount,
    SmartSavingsEvent,
    CompulsorySavingsPolicy,
    SavingsProduct,
    WithdrawalApprovalTier,
    SavingsWithdrawalRequest,
    WithdrawalApprovalStep,
)


class SavingsAccountSerializer(serializers.ModelSerializer):
    client_name = serializers.CharField(source='client.full_name', read_only=True)
    product_name = serializers.CharField(source='product.name', read_only=True)
    contribution_cycle = serializers.CharField(
        source='product.contribution_cycle', read_only=True
    )
    product_contribution_amount = serializers.DecimalField(
        source='product.contribution_amount',
        max_digits=18,
        decimal_places=2,
        read_only=True,
    )
    effective_contribution_amount = serializers.DecimalField(
        max_digits=18,
        decimal_places=2,
        read_only=True,
    )
    current_balance = serializers.DecimalField(
        max_digits=18, decimal_places=2, read_only=True
    )
    available_balance = serializers.DecimalField(
        max_digits=18, decimal_places=2, read_only=True
    )
    smart_savings_active = serializers.SerializerMethodField()

    class Meta:
        model = SavingsAccount
        fields = [
            'id', 'account_number', 'nickname', 'status',
            'client', 'client_name',
            'product', 'product_name',
            'contribution_cycle', 'contribution_amount',
            'product_contribution_amount', 'effective_contribution_amount',
            'contribution_day_of_week',
            'interest_rate', 'interest_calculation_method',
            'minimum_balance', 'allow_overdraft', 'overdraft_limit',
            'auto_renew', 'statement_frequency',
            'opened_on', 'closed_on', 'last_transaction_date',
            'current_balance', 'available_balance',
            'smart_savings_active',
            # Owning branch — bank pickers only offer this branch's accounts.
            'branch',
        ]
        read_only_fields = [
            'account_number', 'current_balance', 'available_balance',
            'smart_savings_active', 'product_contribution_amount',
            'effective_contribution_amount', 'branch',
        ]

    def get_smart_savings_active(self, obj):
        try:
            return obj.smart_account.is_active
        except SavingsAccount.smart_account.RelatedObjectDoesNotExist:
            return False


class ContributionScheduleSerializer(serializers.ModelSerializer):
    client = serializers.IntegerField(source='savings_account.client_id', read_only=True)
    client_name = serializers.CharField(
        source='savings_account.client.full_name', read_only=True
    )
    account_number = serializers.CharField(
        source='savings_account.account_number', read_only=True
    )
    contribution_cycle = serializers.CharField(
        source='savings_account.product.contribution_cycle', read_only=True
    )
    product_name = serializers.CharField(
        source='savings_account.product.name', read_only=True
    )
    paid_by_name = serializers.CharField(
        source='paid_by.get_full_name', read_only=True, default=None
    )

    class Meta:
        model = ContributionSchedule
        fields = [
            'id', 'savings_account', 'account_number',
            'client', 'client_name', 'product_name', 'contribution_cycle',
            'expected_date', 'expected_amount',
            'status', 'paid_on', 'paid_by', 'paid_by_name',
            'savings_transaction',
        ]
        read_only_fields = [
            'status', 'paid_on', 'paid_by', 'savings_transaction',
            'account_number', 'client_name', 'product_name', 'contribution_cycle',
        ]


class SmartSavingsAccountSerializer(serializers.ModelSerializer):
    maturity_date = serializers.DateField(read_only=True)
    matured = serializers.BooleanField(read_only=True)
    client = serializers.IntegerField(source='savings.client_id', read_only=True)
    account_number = serializers.CharField(
        source='savings.account_number', read_only=True
    )
    client_name = serializers.CharField(
        source='savings.client.full_name', read_only=True
    )

    class Meta:
        model = SmartSavingsAccount
        fields = [
            'id', 'savings', 'account_number', 'client', 'client_name',
            'is_active', 'start_date', 'opening_balance',
            'last_interest_date', 'maturity_date', 'matured',
        ]
        read_only_fields = [
            'maturity_date', 'matured', 'last_interest_date',
            'account_number', 'client_name',
        ]


class SmartSavingsEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = SmartSavingsEvent
        fields = ['id', 'account', 'event_type', 'amount', 'details', 'created_at']
        read_only_fields = ['created_at']


class CompulsorySavingsPolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = CompulsorySavingsPolicy
        fields = ['id', 'amount', 'enabled', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


class SavingsGoalSerializer(serializers.ModelSerializer):
    progress_percentage = serializers.DecimalField(
        max_digits=5, decimal_places=2, read_only=True
    )

    class Meta:
        model = SavingsGoal
        fields = [
            'id', 'account', 'name', 'target_amount', 'current_amount',
            'target_date', 'auto_save', 'save_frequency', 'save_amount',
            'status', 'progress_percentage',
        ]
        read_only_fields = ['current_amount', 'progress_percentage']


# ---------------------------------------------------------------------------
# Savings product configuration
# ---------------------------------------------------------------------------

class SavingsProductSerializer(TenantModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)

    class Meta:
        model = SavingsProduct
        fields = [
            'id', 'product', 'product_name',
            'interest_expense_account', 'penalty_income_account',
            'is_daily_contribution', 'first_deposit_is_income', 'first_deposit_income_account',
            'has_savings_cycle', 'cycle_length_months', 'cycle_interest_rate',
            'cycle_break_penalty_rate', 'cycle_auto_renew',
            'withdrawal_needs_approval', 'only_account_manager_can_withdraw',
            'owner', 'branch', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'product_name', 'owner', 'branch', 'created_at', 'updated_at']


# ---------------------------------------------------------------------------
# Withdrawal approval tiers
# ---------------------------------------------------------------------------

class WithdrawalApprovalTierSerializer(serializers.ModelSerializer):
    class Meta:
        model = WithdrawalApprovalTier
        fields = [
            'id', 'owner', 'tier_name', 'min_amount', 'max_amount',
            'required_approvers', 'approver_roles', 'is_active', 'order',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'owner', 'created_at', 'updated_at']


# ---------------------------------------------------------------------------
# Withdrawal requests
# ---------------------------------------------------------------------------

class WithdrawalApprovalStepSerializer(serializers.ModelSerializer):
    approver_name = serializers.SerializerMethodField()

    class Meta:
        model = WithdrawalApprovalStep
        fields = [
            'id', 'step_number', 'approver', 'approver_name',
            'status', 'comment', 'responded_at',
            'created_at',
        ]
        read_only_fields = [
            'id', 'step_number', 'approver', 'approver_name',
            'status', 'comment', 'responded_at', 'created_at',
        ]

    def get_approver_name(self, obj):
        if obj.approver_id:
            return getattr(obj.approver, 'get_full_name', lambda: str(obj.approver))()
        return None


class SavingsWithdrawalRequestSerializer(TenantModelSerializer):
    steps = WithdrawalApprovalStepSerializer(
        source='approval_steps', many=True, read_only=True
    )
    account_number = serializers.CharField(
        source='savings_account.account_number', read_only=True
    )
    client = serializers.IntegerField(source='savings_account.client_id', read_only=True)
    client_name = serializers.CharField(
        source='savings_account.client.full_name', read_only=True
    )
    client_phone = serializers.CharField(
        source='savings_account.client.phone_primary', read_only=True, default=None
    )
    client_bank_name = serializers.CharField(
        source='savings_account.client.bank_name', read_only=True, default=None
    )
    client_bank_account_name = serializers.CharField(
        source='savings_account.client.bank_account_name', read_only=True, default=None
    )
    client_bank_account_number = serializers.CharField(
        source='savings_account.client.bank_account_number', read_only=True, default=None
    )
    client_bvn = serializers.CharField(
        source='savings_account.client.bvn', read_only=True, default=None
    )
    # Account context for the approval modal
    account_current_balance = serializers.SerializerMethodField()
    account_minimum_balance = serializers.DecimalField(
        source='savings_account.minimum_balance',
        max_digits=18, decimal_places=2, read_only=True,
    )
    account_status = serializers.CharField(
        source='savings_account.status', read_only=True
    )
    product_name = serializers.CharField(
        source='savings_account.product.name', read_only=True
    )
    applied_tier_name = serializers.CharField(
        source='applied_tier.tier_name', read_only=True, default=None
    )
    # Cashier account display — set by Branch Manager during first approval step
    cashier_account_name = serializers.SerializerMethodField()

    requested_by_name = serializers.SerializerMethodField()
    disbursed_by_name = serializers.SerializerMethodField()
    rejected_by_name = serializers.SerializerMethodField()

    # Bank account details for disbursement page
    destination_bank_name = serializers.SerializerMethodField()
    destination_account_number = serializers.SerializerMethodField()
    destination_account_name = serializers.SerializerMethodField()

    class Meta:
        model = SavingsWithdrawalRequest
        fields = [
            'id', 'savings_account', 'account_number', 'client', 'client_name',
            'client_phone', 'client_bank_name', 'client_bank_account_name',
            'client_bank_account_number', 'client_bvn',
            'account_current_balance', 'account_minimum_balance',
            'account_status', 'product_name', 'applied_tier_name',
            'requested_by', 'requested_by_name',
            'amount', 'description', 'status', 'payment_method',
            'client_requested_on', 'payout_due_date',
            'required_approvals', 'approvals_received',
            'applied_tier', 'destination_bank_account', 'cashier_account',
            'cashier_account_name',
            'destination_bank_name', 'destination_account_number', 'destination_account_name',
            'journal_entry', 'steps',
            'disbursed_by', 'disbursed_by_name', 'disbursed_at',
            'rejected_by', 'rejected_by_name', 'rejected_at', 'rejection_reason',
            'owner', 'branch', 'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'account_number', 'client_name',
            'client_phone', 'client_bank_name', 'client_bank_account_name',
            'client_bank_account_number', 'client_bvn',
            'account_current_balance', 'account_minimum_balance',
            'account_status', 'product_name', 'applied_tier_name',
            'requested_by_name', 'payment_method', 'payout_due_date',
            'status', 'required_approvals', 'approvals_received',
            'applied_tier', 'journal_entry', 'steps',
            'cashier_account_name',
            'destination_bank_name', 'destination_account_number', 'destination_account_name',
            'disbursed_by', 'disbursed_by_name', 'disbursed_at',
            'rejected_by', 'rejected_by_name', 'rejected_at', 'rejection_reason',
            'owner', 'branch', 'created_at', 'updated_at',
        ]

    def get_account_current_balance(self, obj):
        try:
            return str(obj.savings_account.current_balance)
        except Exception:
            return None

    def get_requested_by_name(self, obj):
        if obj.requested_by_id:
            return getattr(obj.requested_by, 'get_full_name', lambda: str(obj.requested_by))()
        return None

    def get_disbursed_by_name(self, obj):
        if obj.disbursed_by_id:
            return getattr(obj.disbursed_by, 'get_full_name', lambda: str(obj.disbursed_by))()
        return None

    def get_rejected_by_name(self, obj):
        if obj.rejected_by_id:
            return getattr(obj.rejected_by, 'get_full_name', lambda: str(obj.rejected_by))()
        return None

    def get_destination_bank_name(self, obj):
        if obj.destination_bank_account_id:
            try:
                bank = obj.destination_bank_account.bank
                return bank.name if bank else None
            except Exception:
                return None
        return None

    def get_destination_account_number(self, obj):
        if obj.destination_bank_account_id:
            return getattr(obj.destination_bank_account, 'account_number', None)
        return None

    def get_destination_account_name(self, obj):
        if obj.destination_bank_account_id:
            return getattr(obj.destination_bank_account, 'account_name', None)
        return None

    def get_cashier_account_name(self, obj):
        """Return the name of the cashier GL account chosen by the Branch Manager."""
        if obj.cashier_account_id:
            try:
                return obj.cashier_account.name
            except Exception:
                return None
        return None


class WithdrawalApprovalActionSerializer(serializers.Serializer):
    """Used by approve/reject action endpoints."""
    approved = serializers.BooleanField()
    comment = serializers.CharField(required=False, allow_blank=True, default='')
    # Payment routing — required on the first approval step (when payment_method not yet set)
    payment_method = serializers.ChoiceField(
        choices=['cash', 'bank'],
        required=False,
        allow_null=True,
        default=None,
    )
    cashier_account = serializers.IntegerField(
        required=False,
        allow_null=True,
        default=None,
        help_text="GL Account ID for the cashier account (required when payment_method='cash').",
    )


class WithdrawalRejectionSerializer(serializers.Serializer):
    """Used by the reject-disburse action endpoint."""
    comment = serializers.CharField(
        required=True, allow_blank=False, trim_whitespace=True,
        help_text="Reason for rejecting the withdrawal at the disbursement stage.",
    )
