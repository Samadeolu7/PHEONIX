# branches/views.py
import logging

from rest_framework.permissions import IsAuthenticated
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.decorators import action
from rest_framework.response import Response

from common.views import ScopedModelViewSet, resolve_effective_branch
from .models import Branch

logger = logging.getLogger(__name__)


class BranchSerializer(serializers.ModelSerializer):
    """Serializer for Branch model"""
    class Meta:
        model = Branch
        fields =[
            'id', 'name', 'code', 'city', 'state', 'country', 'postal_code',
            'latitude', 'longitude', 'attendance_radius_meters', 'main_bank_account',
            'location_capture_open', 'location_capture_requested_until',
            'location_captured_at', 'location_captured_by_name', 'location_accuracy_meters',
        ]
        read_only_fields = [
            'id', 'tenant', 'is_deleted', 'created_at', 'updated_at',
            'location_capture_requested_until', 'location_captured_at',
            'location_accuracy_meters',
        ]

    location_capture_open = serializers.BooleanField(read_only=True)
    location_captured_by_name = serializers.SerializerMethodField()

    def get_location_captured_by_name(self, obj):
        user = getattr(obj, 'location_captured_by', None)
        if not user:
            return None
        return user.get_full_name() or user.username

    def to_internal_value(self, data):
        # Browsers report coordinates with ~15 decimal places; the model
        # stores 6 (~11 cm). Round instead of rejecting "Use my current
        # location" with a "no more than 6 decimal places" error.
        if hasattr(data, 'copy'):
            data = data.copy()
        for field in ('latitude', 'longitude'):
            value = data.get(field) if hasattr(data, 'get') else None
            if value in (None, ''):
                if field in data:
                    data[field] = None
                continue
            try:
                data[field] = str(
                    Decimal(str(value)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
                )
            except (InvalidOperation, ValueError):
                pass  # let the field report the bad value
        return super().to_internal_value(data)


class BranchViewSet(ScopedModelViewSet):
    """
    ViewSet for managing branches
    """
    permission_module = 'branches'
    permission_page = 'branches'
    queryset = Branch.objects.all()
    serializer_class = BranchSerializer
    permission_classes = [IsAuthenticated]
    # Branch listing is structural data needed by every role (e.g. branch-switcher
    # dropdown for directors). Fine-grained action checks are unnecessary here.
    skip_action_permission = True
    
    def get_queryset(self):
        """
        Override to filter by tenant only (Branch model doesn't have a branch field).
        System admins see all branches across all tenants.
        """
        qs = Branch.objects.all()

        # During OpenAPI/schema generation
        if getattr(self, 'swagger_fake_view', False):
            return qs.none()

        user = getattr(self.request, 'user', None)
        if not user or not user.is_authenticated:
            return qs.none()

        # System admin bypass - sees all branches across all tenants
        if getattr(user, 'is_system_admin', False):
            return qs

        # Filter by tenant only (don't filter by branch since Branch is the branch)
        if hasattr(user, 'tenant') and user.tenant:
            return qs.filter(tenant=user.tenant, is_deleted=False)

        # Fallback: return empty queryset if user has no tenant
        return qs.none()

    # The office location staff clock in/out against. Only admins and
    # directors may set or move it — otherwise anyone could move "the
    # office" to wherever they happen to be.
    LOCATION_FIELDS = ('latitude', 'longitude', 'attendance_radius_meters')

    def _guard_location_change(self, serializer):
        data = serializer.validated_data
        instance = serializer.instance
        if instance is None:
            changed = any(data.get(f) is not None for f in ('latitude', 'longitude'))
        else:
            changed = any(
                f in data and data[f] != getattr(instance, f) for f in self.LOCATION_FIELDS
            )
        if changed and not self._is_elevated_user(self.request.user):
            raise PermissionDenied(
                'Only administrators and directors can set a branch\'s office location.'
            )

    def _location_changed(self, serializer):
        data = serializer.validated_data
        instance = serializer.instance
        if instance is None:
            return any(data.get(f) is not None for f in ('latitude', 'longitude'))
        return any(f in data and data[f] != getattr(instance, f) for f in ('latitude', 'longitude'))

    def _accuracy_from_request(self):
        try:
            value = self.request.data.get('location_accuracy_meters')
            return max(0, round(float(value))) if value not in (None, '') else None
        except (TypeError, ValueError, AttributeError):
            return None

    def perform_create(self, serializer):
        self._guard_location_change(serializer)
        point_set = self._location_changed(serializer)
        super().perform_create(serializer)
        if point_set and serializer.instance is not None:
            self._record_capture(serializer.instance, self.request.user, self._accuracy_from_request())

    def perform_update(self, serializer):
        self._guard_location_change(serializer)
        point_changed = self._location_changed(serializer)
        super().perform_update(serializer)
        if point_changed and serializer.instance is not None:
            self._record_capture(serializer.instance, self.request.user, self._accuracy_from_request())

    @staticmethod
    def _record_capture(branch, user, accuracy):
        from django.utils import timezone
        cleared = branch.latitude is None or branch.longitude is None
        branch.location_captured_at = None if cleared else timezone.now()
        branch.location_captured_by = None if cleared else user
        branch.location_accuracy_meters = None if cleared else accuracy
        # Setting the point closes any pending "ask the branch" request.
        branch.location_capture_requested_until = None
        branch.save(update_fields=[
            'latitude', 'longitude', 'location_captured_at', 'location_captured_by',
            'location_accuracy_meters', 'location_capture_requested_until', 'updated_at',
        ])

    # ------------------------------------------------------------------
    # Ask a branch to capture its own office location
    # ------------------------------------------------------------------

    # A fix worse than this isn't precise enough to be every staff
    # member's reference point.
    MAX_CAPTURE_ACCURACY_M = 100
    CAPTURE_WINDOW_HOURS = 24

    @action(detail=True, methods=['post'], url_path='request-location-capture')
    def request_location_capture(self, request, pk=None):
        """
        Director/admin: let staff at this branch record its office location
        from their phone, once, within the next CAPTURE_WINDOW_HOURS hours.
        Send {"cancel": true} to withdraw the request.
        """
        from datetime import timedelta
        from django.utils import timezone

        if not self._is_elevated_user(request.user):
            raise PermissionDenied('Only administrators and directors can ask a branch to capture its location.')
        branch = self.get_object()
        if request.data.get('cancel'):
            branch.location_capture_requested_until = None
            branch.location_capture_requested_by = None
        else:
            branch.location_capture_requested_until = timezone.now() + timedelta(hours=self.CAPTURE_WINDOW_HOURS)
            branch.location_capture_requested_by = request.user
        branch.save(update_fields=[
            'location_capture_requested_until', 'location_capture_requested_by', 'updated_at',
        ])
        return Response(self.get_serializer(branch).data)

    @action(detail=True, methods=['post'], url_path='capture-location')
    def capture_location(self, request, pk=None):
        """
        Record this branch's office location from the caller's device:
        {"latitude", "longitude", "accuracy"}. Allowed for directors/admins
        at any time, and for staff acting in this branch while a director's
        capture request is open. The fix must be accurate to
        MAX_CAPTURE_ACCURACY_M meters or better.
        """
        branch = self.get_object()
        user = request.user
        elevated = self._is_elevated_user(user)

        if not elevated:
            if not branch.location_capture_open:
                raise PermissionDenied(
                    'This branch has not been asked to capture its location. '
                    'Ask an administrator or director to request it.'
                )
            acting = resolve_effective_branch(request) or getattr(user, 'branch', None)
            if acting is None or acting.pk != branch.pk:
                raise PermissionDenied(
                    f'You can only capture the location of the branch you are working in. '
                    f'Switch to {branch.name} or ask someone there.'
                )

        try:
            lat = Decimal(str(request.data.get('latitude'))).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
            lng = Decimal(str(request.data.get('longitude'))).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
            accuracy = float(request.data.get('accuracy'))
        except (InvalidOperation, TypeError, ValueError):
            return Response(
                {'error': 'latitude, longitude and accuracy are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not (-90 <= lat <= 90 and -180 <= lng <= 180) or accuracy < 0:
            return Response({'error': 'Invalid coordinates.'}, status=status.HTTP_400_BAD_REQUEST)
        if accuracy > self.MAX_CAPTURE_ACCURACY_M:
            return Response(
                {
                    'error': (
                        f'Your location is only accurate to about {accuracy:.0f} m — it needs to be '
                        f'within {self.MAX_CAPTURE_ACCURACY_M} m. Turn on GPS / high-accuracy location, '
                        'stand near a window inside the office, wait a moment and try again.'
                    ),
                    'accuracy': round(accuracy),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        branch.latitude = lat
        branch.longitude = lng
        self._record_capture(branch, user, round(accuracy))
        logger.info(
            'Office location for branch %s captured by user %s (±%.0f m)',
            branch.pk, getattr(user, 'pk', None), accuracy,
        )
        return Response(self.get_serializer(branch).data)

    @action(detail=False, methods=['post'], url_path='clone-config')
    def clone_config(self, request):
        """
        Clone configuration data (chart of accounts, products, loan/savings products,
        fee structures, expense/income categories, inventory items, HR components, etc.)
        from one branch to another within the same organisation.

        Transactions, client data, staff records, and bank accounts are never copied.

        Request body:
            source_branch_id (int): branch to copy FROM
            target_branch_id (int): branch to copy INTO
            dry_run (bool, optional): if true, computes the exact same
                created/skipped/error summary without persisting anything —
                use this to preview the clone before committing to it.

        Only directors, admins, operations managers, and owners may perform this.
        """
        from .services import BranchCloneService

        user = request.user
        if not self._is_elevated_user(user):
            return Response(
                {'detail': 'Only directors and administrators can clone branch configuration.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        source_id = request.data.get('source_branch_id')
        target_id = request.data.get('target_branch_id')

        if not source_id or not target_id:
            return Response(
                {'detail': 'Both source_branch_id and target_branch_id are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            source_id = int(source_id)
            target_id = int(target_id)
        except (TypeError, ValueError):
            return Response(
                {'detail': 'source_branch_id and target_branch_id must be integers.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if source_id == target_id:
            return Response(
                {'detail': 'Source and target branches must be different.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        dry_run = bool(request.data.get('dry_run', False))

        tenant = getattr(user, 'tenant', None)
        try:
            source = Branch.objects.get(pk=source_id, tenant=tenant, is_deleted=False)
            target = Branch.objects.get(pk=target_id, tenant=tenant, is_deleted=False)
        except Branch.DoesNotExist:
            return Response(
                {'detail': 'One or both branches were not found in your organisation.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            result = BranchCloneService(source, target, user).clone(dry_run=dry_run)
            total_created = sum(result['created'].values())
            total_skipped = sum(result['skipped'].values())
            if dry_run:
                verb, exist_phrase = 'Would clone', 'already exist and would be skipped'
            else:
                verb, exist_phrase = 'Cloned', 'already existed and were skipped'
            return Response(
                {
                    'success': True,
                    'message': (
                        f'{verb} {total_created} records from "{source}" to "{target}". '
                        f'{total_skipped} {exist_phrase}. '
                        f'{len(result["errors"])} warning(s).'
                    ),
                    **result,
                },
                status=status.HTTP_200_OK,
            )
        except Exception as exc:
            logger.exception(
                'Branch config clone failed: source=%s target=%s', source_id, target_id
            )
            return Response(
                {'detail': f'Clone failed: {exc}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

