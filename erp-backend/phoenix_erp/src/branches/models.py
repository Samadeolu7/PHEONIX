from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from common.base import TimeStampedModel, SoftDeleteModel

class Branch(TimeStampedModel, SoftDeleteModel):
    """
    Represents a physical branch or business unit.
    """
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=10, unique=True)
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    # ── Branch Contact Details ─────────────────────────────────────────────────
    phone = models.CharField(max_length=50, blank=True, help_text='Branch phone number')
    email = models.EmailField(blank=True, help_text='Branch email address')

    # ── Branch Address (structured) ────────────────────────────────────────────
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    
    # GPS coordinates for attendance validation
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
        help_text="Branch latitude for GPS-based attendance validation"
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
        help_text="Branch longitude for GPS-based attendance validation"
    )
    attendance_radius_meters = models.PositiveIntegerField(
        default=50,
        validators=[MinValueValidator(10), MaxValueValidator(50000)],
        help_text="Office building geofence radius in meters. Clock-in may allow additional room for reported GPS accuracy. Ignored if latitude/longitude aren't set."
    )

    # Office-location capture. A director/admin "asks the branch" to record
    # its location: while location_capture_requested_at is set, every staff
    # member acting in this branch is held at a full-screen prompt until
    # they submit a precise reading (BranchLocationReading). The branch's
    # point is the most precise reading (or one the director picks); the
    # request stays open until a director/admin closes it.
    location_capture_requested_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When the open office-location capture request started (null = no open request)",
    )
    location_capture_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', help_text="Director/admin who asked the branch to capture its location",
    )
    location_captured_at = models.DateTimeField(null=True, blank=True)
    location_captured_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', help_text="Who last set the office location",
    )
    location_accuracy_meters = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Device-reported accuracy of the captured office location, in meters",
    )

    @property
    def location_capture_open(self):
        return self.location_capture_requested_at is not None

    # Multi-tenancy support
    tenant = models.ForeignKey(
        'users.Tenant',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='%(app_label)s_%(class)s_set',
        help_text='Tenant (organization) this record belongs to'
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='%(class)s_owned',
        help_text='User who owns/manages this record'
    )

    # ── Default bank account for EOD cash sweep (Feature #13) ─────────────────
    main_bank_account = models.ForeignKey(
        'banks.BankAccount',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='primary_for_branches',
        help_text=(
            "The branch's main bank account. "
            "Cash collected by COs is swept into this account's GL during daily reconciliation."
        ),
    )

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'branches'

    def __str__(self):
        return f"{self.code} - {self.name}"

    def get_formatted_address(self) -> str:
        """Return a printable multi-line address for this branch."""
        parts = [p for p in [
            self.address,
            self.city,
            ', '.join(filter(None, [self.state, self.postal_code])),
            self.country,
        ] if p]
        return '\n'.join(parts)

    def get_full_contact_block(self) -> str:
        """Return a one-liner contact string (phone + email) for document footers."""
        parts = []
        if self.phone:
            parts.append(f"Tel: {self.phone}")
        if self.email:
            parts.append(f"Email: {self.email}")
        return '  |  '.join(parts)


class BranchLocationReading(models.Model):
    """
    One staff member's GPS reading of their branch's office, submitted
    while a capture request was open. Kept so the director can compare
    readings and pick the right one.
    """
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='location_readings')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    accuracy_meters = models.PositiveIntegerField()
    # Which request this reading answered (the branch's requested_at then).
    request_started_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['accuracy_meters', 'created_at']
        indexes = [models.Index(fields=['branch', 'request_started_at'])]

    def __str__(self):
        return f"{self.branch} reading by {self.user} (±{self.accuracy_meters} m)"
