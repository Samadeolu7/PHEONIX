# branches/views.py
import logging

from rest_framework.permissions import IsAuthenticated
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.decorators import action
from rest_framework.response import Response

from common.views import ScopedModelViewSet, resolve_effective_branch
from .models import Branch, BranchLocationReading

logger = logging.getLogger(__name__)


class BranchSerializer(serializers.ModelSerializer):
    """Serializer for Branch model"""
    class Meta:
        model = Branch
        fields =[
            'id', 'name', 'code', 'city', 'state', 'country', 'postal_code',
            'latitude', 'longitude', 'attendance_radius_meters', 'main_bank_account',
            'location_capture_open', 'location_capture_requested_at',
            'location_readings_count',
            'location_captured_at', 'location_captured_by_name', 'location_accuracy_meters',
        ]
        read_only_fields = [
            'id', 'tenant', 'is_deleted', 'created_at', 'updated_at',
            'location_capture_requested_at', 'location_captured_at',
            'location_accuracy_meters',
        ]

    location_capture_open = serializers.BooleanField(read_only=True)
    location_captured_by_name = serializers.SerializerMethodField()
    location_readings_count = serializers.SerializerMethodField()

    def get_location_readings_count(self, obj):
        if obj.location_capture_requested_at is None:
            return 0
        return obj.location_readings.filter(
            request_started_at=obj.location_capture_requested_at
        ).count()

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
        """Stamp who set the branch's point, when, and how precise it was."""
        from django.utils import timezone
        cleared = branch.latitude is None or branch.longitude is None
        branch.location_captured_at = None if cleared else timezone.now()
        branch.location_captured_by = None if cleared else user
        branch.location_accuracy_meters = None if cleared else accuracy
        branch.save(update_fields=[
            'latitude', 'longitude', 'location_captured_at', 'location_captured_by',
            'location_accuracy_meters', 'updated_at',
        ])

    # ------------------------------------------------------------------
    # Ask a branch to capture its own office location
    # ------------------------------------------------------------------
    #
    # While a request is open, every staff member (other than directors /
    # admins — capture_exempt) acting in
    # the branch is held at a full-screen prompt in the app until they
    # submit a reading at least this precise. Each reading is kept; the
    # branch's point is the most precise one (or one the director picks),
    # and the request stays open until a director/admin closes it.

    MAX_CAPTURE_ACCURACY_M = 100

    def _require_elevated(self, message):
        if not self._is_elevated_user(self.request.user):
            raise PermissionDenied(message)

    @staticmethod
    def _readings_for(branch, started_at):
        return BranchLocationReading.objects.filter(
            branch=branch, request_started_at=started_at,
        ).select_related('user')

    def _acting_branch(self, request):
        return resolve_effective_branch(request) or getattr(request.user, 'branch', None)

    @staticmethod
    def capture_exempt(user):
        """
        Who is never held at the capture prompt: the people who run the
        request (system admins, the owner, directors/administrators). Every
        other staff member is held while acting in the branch — including
        ones whose role can see every branch, and ones switched in on a
        temporary branch grant.
        """
        if getattr(user, 'is_system_admin', False):
            return True
        if callable(getattr(user, 'is_owner', None)) and user.is_owner():
            return True
        try:
            from django.db.models import Q
            return user.roles.filter(is_active=True).filter(
                Q(name__icontains='director') | Q(name__icontains='admin')
            ).exists()
        except Exception:
            return False

    @classmethod
    def capture_needed(cls, user, branch):
        """True when `user`, acting in `branch`, still has to send a reading."""
        started_at = getattr(branch, 'location_capture_requested_at', None)
        if started_at is None or cls.capture_exempt(user):
            return False
        return not BranchLocationReading.objects.filter(
            branch=branch, request_started_at=started_at, user=user,
        ).exists()

    @classmethod
    def _still_to_send(cls, branch, started_at):
        """Active staff of `branch` (home or temporary grant) with no reading yet."""
        from django.contrib.auth import get_user_model
        from django.db.models import Q
        from permissions.services import get_temp_branch_ids
        from permissions.models import UserPermissionOverride

        granted_ids = set(
            UserPermissionOverride.objects.filter(
                target_branch=branch, is_active=True, is_suspended=False,
            ).values_list('user_id', flat=True)
        )
        sent_ids = set(
            BranchLocationReading.objects.filter(
                branch=branch, request_started_at=started_at,
            ).values_list('user_id', flat=True)
        )
        users = get_user_model().objects.filter(
            Q(branch=branch) | Q(pk__in=granted_ids), is_active=True,
        ).exclude(pk__in=sent_ids).distinct().order_by('first_name', 'username')
        rows = []
        for u in users:
            if cls.capture_exempt(u):
                continue
            on_grant = u.branch_id != branch.pk
            if on_grant and branch.pk not in get_temp_branch_ids(u):
                continue  # grant expired
            rows.append({
                'id': u.pk,
                'name': u.get_full_name() or u.username,
                'temporary': on_grant,
            })
        return rows

    @action(detail=True, methods=['post'], url_path='request-location-capture')
    def request_location_capture(self, request, pk=None):
        """
        Director/admin: open a capture request for this branch — its staff
        must each record the office location before using the app — or
        close it with {"close": true}. Stays open until closed.
        """
        from django.utils import timezone

        self._require_elevated('Only administrators and directors can ask a branch to capture its location.')
        branch = self.get_object()
        if request.data.get('close') or request.data.get('cancel'):
            branch.location_capture_requested_at = None
        elif branch.location_capture_requested_at is None:
            branch.location_capture_requested_at = timezone.now()
            branch.location_capture_requested_by = request.user
        branch.save(update_fields=[
            'location_capture_requested_at', 'location_capture_requested_by', 'updated_at',
        ])
        return Response(self.get_serializer(branch).data)

    @action(detail=False, methods=['get'], url_path='location-capture-status')
    def location_capture_status(self, request):
        """
        Whether the caller must record their branch's office location before
        using the app: their acting branch has an open request and they
        haven't submitted a reading for it yet. Directors/admins never are
        (capture_exempt).
        """
        branch = self._acting_branch(request)
        if branch is not None:
            branch = Branch.objects.filter(pk=branch.pk).first()
        required = branch is not None and self.capture_needed(request.user, branch)
        return Response({
            'required': required,
            'branch': {'id': branch.pk, 'name': branch.name} if (branch and required) else None,
            'max_accuracy_meters': self.MAX_CAPTURE_ACCURACY_M,
        })

    @action(detail=True, methods=['post'], url_path='capture-location')
    def capture_location(self, request, pk=None):
        """
        Record this branch's office location from the caller's device:
        {"latitude", "longitude", "accuracy"} (accuracy ≤ MAX_CAPTURE_ACCURACY_M).
        Staff: only for the branch they're acting in, while a request is
        open — saved as a reading; the most precise reading becomes the
        branch's point. Directors/admins: any time; with no open request
        it sets the point directly.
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
            acting = self._acting_branch(request)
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
                        'stand near a window inside the office, wait a moment and try again. '
                        'On a computer without GPS, use your phone instead.'
                    ),
                    'accuracy': round(accuracy),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        accuracy_m = round(accuracy)
        started_at = branch.location_capture_requested_at
        if started_at is None:
            # Director setting the point directly, no request open.
            branch.latitude, branch.longitude = lat, lng
            self._record_capture(branch, user, accuracy_m)
        else:
            reading = BranchLocationReading.objects.create(
                branch=branch, user=user, latitude=lat, longitude=lng,
                accuracy_meters=accuracy_m, request_started_at=started_at,
            )
            best = self._readings_for(branch, started_at).order_by('accuracy_meters', 'created_at').first()
            if best is not None and best.pk == reading.pk:
                branch.latitude, branch.longitude = lat, lng
                self._record_capture(branch, user, accuracy_m)
        logger.info(
            'Office location reading for branch %s by user %s (±%.0f m)',
            branch.pk, getattr(user, 'pk', None), accuracy,
        )
        return Response(self.get_serializer(branch).data)

    @action(detail=True, methods=['get'], url_path='location-readings')
    def location_readings(self, request, pk=None):
        """Director/admin: the readings sent for the open (or most recent) request."""
        from hr.utils import calculate_distance

        self._require_elevated('Only administrators and directors can view location readings.')
        branch = self.get_object()
        started_at = branch.location_capture_requested_at or (
            BranchLocationReading.objects.filter(branch=branch)
            .order_by('-request_started_at').values_list('request_started_at', flat=True).first()
        )
        rows = []
        if started_at is not None:
            for r in self._readings_for(branch, started_at).order_by('accuracy_meters', 'created_at'):
                distance = None
                if branch.latitude is not None and branch.longitude is not None:
                    distance = round(calculate_distance(branch.latitude, branch.longitude, r.latitude, r.longitude) * 1000)
                rows.append({
                    'id': r.pk,
                    'user_name': r.user.get_full_name() or r.user.username,
                    'latitude': str(r.latitude),
                    'longitude': str(r.longitude),
                    'accuracy_meters': r.accuracy_meters,
                    'created_at': r.created_at,
                    'distance_from_point_meters': distance,
                    'is_current_point': branch.latitude == r.latitude and branch.longitude == r.longitude,
                })
        return Response({
            'request_open': branch.location_capture_open,
            'request_started_at': started_at,
            'readings': rows,
            'still_to_send': (
                self._still_to_send(branch, started_at) if branch.location_capture_open else []
            ),
        })

    @action(detail=True, methods=['post'], url_path='use-location-reading')
    def use_location_reading(self, request, pk=None):
        """Director/admin: make one of the readings the branch's office point."""
        self._require_elevated('Only administrators and directors can choose the office location.')
        branch = self.get_object()
        reading = BranchLocationReading.objects.filter(
            branch=branch, pk=request.data.get('reading_id'),
        ).select_related('user').first()
        if reading is None:
            return Response({'error': 'Reading not found.'}, status=status.HTTP_404_NOT_FOUND)
        branch.latitude, branch.longitude = reading.latitude, reading.longitude
        self._record_capture(branch, reading.user, reading.accuracy_meters)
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

