"""
Django settings for phoenix project - PRODUCTION READY

This file uses environment variables for all sensitive data.
Add a .env file or set environment variables before deploying.
"""

import os
import sys
from pathlib import Path
from datetime import timedelta

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from a .env file if present
try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / '.env')
except Exception:
    # If python-dotenv is not installed or .env is missing, continue silently
    pass

# ==================================================
# SECURITY SETTINGS
# ==================================================

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY:
    if os.environ.get('DEBUG', 'True') == 'True':
        SECRET_KEY = 'django-insecure-dev-only-never-use-in-production'
    else:
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured(
            'SECRET_KEY environment variable is required in production. '
            'Set it in your .env file or deployment environment.'
        )

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.environ.get('DEBUG', 'True') == 'True'  # Default to True for development

SECURE_SSL_REDIRECT = False  # Disable HTTP->HTTPS redirect
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

USE_X_FORWARDED_HOST = True
USE_X_FORWARDED_PORT = True

SECURE_HSTS_SECONDS = 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

SESSION_COOKIE_SECURE = False  # Allow cookies over HTTP internally
CSRF_COOKIE_SECURE = False
# Allowed hosts from environment variable (comma-separated)
# Support for multi-tenancy with subdomains and custom domains
ALLOWED_HOSTS = [
    "localhost",
    "127.0.0.1",
    "testserver",
    ".localhost",                    # Allow any subdomain of localhost (tenant1.localhost)
    ".krystartrust.ng",              # Allow any subdomain (erp.krystartrust.ng, api.kti.krystartrust.ng, etc.)
    ".mastermouldersacademy.org",    # Custom-domain tenant
    "erp.krystartrust.ng",           # KTI frontend
    "api.kti.krystartrust.ng",       # KTI backend API
    "flower.kti.krystartrust.ng",    # KTI Flower dashboard
]

# Add additional hosts from environment variable
if os.environ.get('ALLOWED_HOSTS'):
    ALLOWED_HOSTS.extend(os.environ.get('ALLOWED_HOSTS', '').split(','))

# Dynamically allow the container's own IP(s) so Traefik health checks
# (which set Host: <container-ip>:<port>) are never rejected.
# Docker IPs change on every compose up so they cannot be hardcoded.
import socket as _socket
try:
    _, _, _container_ips = _socket.gethostbyname_ex(_socket.gethostname())
    ALLOWED_HOSTS.extend(_container_ips)
except OSError:
    pass

# In production, you should:
# 1. Set ALLOWED_HOSTS env var to your actual domain(s)
# 2. Configure DNS wildcard: *.yourdomain.com → your server IP
# 3. Configure SSL wildcard certificate for *.yourdomain.com

# Disable SSL redirect for tests
# Check if running tests via environment variable or test command
TESTING = (
    os.environ.get('TESTING', '').lower() == 'true' or
    'test' in sys.argv or
    'pytest' in sys.argv[0] if sys.argv else False
)

# Check if running dev server
RUNNING_DEVSERVER = ('runserver' in sys.argv)

# ==================================================
# TRAEFIK/PROXY CONFIGURATION
# ==================================================
# Trust the X-Forwarded-Proto header from Traefik/reverse proxy
# This allows Django to detect HTTPS connections correctly
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Trust forwarded host and port headers from Traefik
USE_X_FORWARDED_HOST = True
USE_X_FORWARDED_PORT = True

# ==================================================
# SSL/HTTPS SETTINGS
# ==================================================
# Only enforce HTTPS redirect in production (not dev server, not tests, not internal docker)
# Traefik handles SSL termination, internal Docker network uses HTTP
if not DEBUG and not RUNNING_DEVSERVER and not TESTING:
    # SSL redirect is handled by Traefik, not Django
    SECURE_SSL_REDIRECT = False  # Traefik does this
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    # HSTS headers - let Traefik handle these
    # SECURE_HSTS_SECONDS = 31536000
    # SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    # SECURE_HSTS_PRELOAD = True
    X_FRAME_OPTIONS = 'DENY'
else:
    # Development/Test settings - disable SSL requirements
    SECURE_SSL_REDIRECT = False
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False

# Custom user model
AUTH_USER_MODEL = 'users.User'

# ==================================================
# TENANT CONFIGURATION
# ==================================================

# Allow requests without tenant in development mode
# Set to False in production to enforce tenant requirement
REQUIRE_TENANT = os.environ.get('REQUIRE_TENANT', 'True' if not DEBUG else 'False') == 'True'

# Default tenant slug to use when none is detected (for development)
DEFAULT_TENANT_SLUG = os.environ.get('DEFAULT_TENANT_SLUG', 'mt')

# ==================================================
# APPLICATION DEFINITION
# ==================================================

INSTALLED_APPS = [
    # Must come before django.contrib.staticfiles so Channels can override
    # the `runserver` command with its own dev-server (serves ASGI locally).
    'channels',

    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    
    # Third-party apps
    'rest_framework',
    'rest_framework.authtoken',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'django_celery_beat',
    'django_celery_results',
    'drf_spectacular',
    'corsheaders',
    'django_extensions',
    'django_filters',
    
    # Phoenix ERP apps
    'core',
    'common',
    'users',
    'accounts',
    'transactions',
    'automations',
    'branches',
    'phoenix',
    'hr',
    'clients',
    'dashboards',
    'products',
    'reports',
    'loans',
    'savings',
    'liabilities',
    'incomes',
    'expenses',
    'tickets',
    'inventory',
    'assets',
    'analytics',
    'procurement',
    'widgets',
    'pages',
    'queries',  # Temporarily disabled - needs migrations
    'jobs',
    'notifications',
    'receivables',  # Unified AR module
    'cash_management',
    'budgets',  # Budget management and variance reporting
    'banks',  # Bank management system
    'interbranch',  # Inter-branch transfers
    'treasury',  # Bank borrowings + per-branch liquidity gate
    'internal_api',  # Internal endpoints consumed by Java microservices
    'permissions',  # Granular scope-aware permission system
    'threads',  # Contextual page-anchored discussion threads
    'portal',  # Client-facing customer portal (registration + online loan applications)
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.middleware.gzip.GZipMiddleware',           # compress API responses
    'django.middleware.http.ConditionalGetMiddleware', # ETag / Last-Modified support
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    # Tenant middleware - must be after authentication
    'common.middleware.TenantMiddleware',  # Identifies tenant from subdomain/domain
    # 'common.middleware.TenantFeatureMiddleware',  # Checks feature access
    'common.middleware.AuditContextMiddleware',   # Threads user+IP into audit signals
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

# Add subscription middleware only if not testing
if not TESTING:
    MIDDLEWARE.append('accounts.middleware.SubscriptionAccessMiddleware')

ROOT_URLCONF = 'phoenix.urls'

# ==================================================
# CORS CONFIGURATION
# ==================================================
# The frontend at https://erp.krystartrust.ng makes direct CORS requests to
# https://api.erp.krystartrust.ng/api/... — no reverse-proxy rewrite needed.
# django-cors-headers handles the Access-Control-Allow-Origin header.

CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        'CORS_ALLOWED_ORIGINS',
        'https://erp.krystartrust.ng,'
        'https://api.kti.krystartrust.ng,'
        'https://erp.mastermouldersacademy.org,'
        'https://erp-cgun.vercel.app,'
        'http://localhost:3000,'
        'http://localhost:5173,'
        'http://localhost:4173,'
        'http://127.0.0.1:4173,'
        'http://127.0.0.1:3000,'
        'http://127.0.0.1:5173',
    ).split(',')
    if origin.strip()
]

CORS_ALLOW_CREDENTIALS = True

CORS_ALLOW_METHODS = [
    'DELETE',
    'GET',
    'OPTIONS',
    'PATCH',
    'POST',
    'PUT',
]

CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'origin',
    'user-agent',
    'x-branch-id',
    'x-csrftoken',
    'x-requested-with',
    'x-tenant-id',
    'x-tenant-slug',
    'x-portal-request',  # CSRF guard header for the customer portal
]

# Cache preflight responses for 10 minutes to reduce OPTIONS round-trips
CORS_PREFLIGHT_MAX_AGE = 600

# ==================================================
# REST FRAMEWORK CONFIGURATION
# ==================================================

REST_FRAMEWORK = {
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'users.authentication.ActiveUserJWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'common.pagination.StandardResultsPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ] if not DEBUG else [
        'rest_framework.renderers.JSONRenderer',
        'rest_framework.renderers.BrowsableAPIRenderer',
    ],
    # Serialize Decimal as numeric (not string) so chart libraries and frontend
    # receive proper JSON numbers while still using Decimal precision internally.
    'COERCE_DECIMAL_TO_STRING': False,
    'EXCEPTION_HANDLER': 'common.error_handlers.custom_exception_handler',
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        # Per-minute windows: the ERP polls heavily (dashboards, auto-refreshing
        # reports, notifications), so hourly caps locked busy users out for up
        # to an hour. A per-minute cap still stops runaway scripts, and the
        # worst-case wait is under a minute.
        # 'anon' is counted per IP and covers token refresh, so a whole office
        # behind one public IP shares it - keep it generous.
        'anon': '60/minute',
        'user': '300/minute',
        'login': '5/minute',
        'password_reset': '3/hour',
        'register': '10/hour',
        # Customer portal (per client IP unless noted)
        'portal_anon': '120/minute',
        'portal_login': '10/minute',
        'portal_register': '5/hour',
        'portal_password_reset': '5/hour',
        'portal_verify': '20/hour',
        'portal_apply': '10/day',  # per customer
        'portal_upload': '40/day',  # per customer
    },
}

# ==================================================
# CUSTOMER PORTAL
# ==================================================
# See portal/models.py for the security model.
PORTAL = {
    # Where links in portal emails point (the public frontend).
    'FRONTEND_URL': os.environ.get('PORTAL_FRONTEND_URL', 'http://localhost:5173'),
    'SESSION_COOKIE_NAME': 'phx_portal_session',
    'SESSION_IDLE_MINUTES': int(os.environ.get('PORTAL_SESSION_IDLE_MINUTES', '30')),
    'SESSION_ABSOLUTE_HOURS': int(os.environ.get('PORTAL_SESSION_ABSOLUTE_HOURS', '12')),
    # Secure cookies everywhere except plain-HTTP local development.
    'COOKIE_SECURE': os.environ.get('PORTAL_COOKIE_SECURE', str(not DEBUG)).lower() == 'true',
    # Strict works because the frontend and API share a registrable domain
    # (erp.krystartrust.ng -> api.kti.krystartrust.ng). Use 'Lax' only if needed.
    'COOKIE_SAMESITE': os.environ.get('PORTAL_COOKIE_SAMESITE', 'Strict'),
    'COOKIE_DOMAIN': os.environ.get('PORTAL_COOKIE_DOMAIN', '') or None,
    'LOCKOUT_THRESHOLD': int(os.environ.get('PORTAL_LOCKOUT_THRESHOLD', '5')),
    'LOCKOUT_MINUTES': int(os.environ.get('PORTAL_LOCKOUT_MINUTES', '15')),
    # Number of reverse proxies (Traefik) in front of Django, used to find the
    # real client IP for throttling without trusting client-supplied XFF.
    'TRUSTED_PROXY_COUNT': int(os.environ.get('PORTAL_TRUSTED_PROXY_COUNT', '1')),
}

# ==================================================
# JWT CONFIGURATION
# ==================================================

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=2),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'UPDATE_LAST_LOGIN': True,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
    'AUTH_TOKEN_CLASSES': ('rest_framework_simplejwt.tokens.AccessToken',),
    'TOKEN_TYPE_CLAIM': 'token_type',
    'JTI_CLAIM': 'jti',
    # Also require is_active_user, so deactivated/deleted staff can't log in or refresh
    'USER_AUTHENTICATION_RULE': 'users.authentication.user_authentication_rule',
}

AUTHENTICATION_BACKENDS = ['users.authentication.ActiveUserModelBackend']

# Anonymous self-registration (creates a new Tenant owned by the caller).
# Off by default; enable only for deliberate public sign-up deployments.
ALLOW_SELF_REGISTRATION = os.environ.get('ALLOW_SELF_REGISTRATION', 'False').lower() == 'true'

# ==================================================
# TEMPLATES CONFIGURATION
# ==================================================

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'phoenix.wsgi.application'

# ==================================================
# DATABASE CONFIGURATION
# ==================================================

_db_password = os.environ.get('DB_PASSWORD', '')
if not _db_password and not DEBUG:
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured(
        'DB_PASSWORD environment variable is required in production. '
        'Set it in your .env file or deployment environment.'
    )

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'phoenix_db'),
        'USER': os.environ.get('DB_USER', 'postgres'),
        'PASSWORD': _db_password,
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
        'ATOMIC_REQUESTS': True,
        'CONN_MAX_AGE': 600,
        'OPTIONS': {
            'client_encoding': 'UTF8',
            'connect_timeout': 10,
        },
    }
}

# ==================================================
# PASSWORD VALIDATION
# ==================================================

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {
            'min_length': 8,
        }
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# ==================================================
# INTERNATIONALIZATION
# ==================================================

LANGUAGE_CODE = 'en-us'
TIME_ZONE = os.environ.get('TIME_ZONE', 'UTC')
USE_I18N = False  # App is English-only; disabling saves per-request locale overhead
USE_TZ = True

# Local time zone staff clock in/out in: decides which calendar day a
# clock-in belongs to and the times stored on Attendance. TIME_ZONE stays
# UTC by default for everything else; set ATTENDANCE_TIME_ZONE (or a
# non-UTC TIME_ZONE) to change it.
ATTENDANCE_TIME_ZONE = os.environ.get(
    'ATTENDANCE_TIME_ZONE',
    TIME_ZONE if TIME_ZONE != 'UTC' else 'Africa/Lagos',
)

# Nightly absence marking (hr.services.absence_marking): a working day with
# no clock-in becomes "absent" (or "on_leave" under approved leave). Never
# marks days before this date, so turning it on doesn't back-fill history
# (the HR memo making clock-in mandatory went out on 2026-12-08).
ATTENDANCE_ABSENCE_MARKING_START = os.environ.get('ATTENDANCE_ABSENCE_MARKING_START', '2026-12-09')
# Working weekdays, Monday=0 ... Sunday=6.
ATTENDANCE_WORKING_WEEKDAYS = os.environ.get('ATTENDANCE_WORKING_WEEKDAYS', '0,1,2,3,4')

# Web Push (notifications on staff phones / installed app). Generate the key
# pair once with `python manage.py generate_vapid_keys`; push is off until
# both keys are set. WEB_PUSH_CONTACT is a mailto: or https: address the
# push services (Google, Apple, Mozilla) can reach about this sender.
WEB_PUSH_VAPID_PUBLIC_KEY = os.environ.get('WEB_PUSH_VAPID_PUBLIC_KEY', '')
WEB_PUSH_VAPID_PRIVATE_KEY = os.environ.get('WEB_PUSH_VAPID_PRIVATE_KEY', '')
WEB_PUSH_CONTACT = os.environ.get('WEB_PUSH_CONTACT', '')

# Office hours (attendance time zone, HH:MM) during which the web app
# records where logged-in staff are (hr.StaffLocationPing).
# Detailed office-hours location readings and app events are kept this
# many days (about 6 months); older days are condensed into one summary
# per staff member per day by the nightly hr.tasks.purge_old_location_log.
LOCATION_LOG_RETENTION_DAYS = int(os.environ.get('LOCATION_LOG_RETENTION_DAYS', '183'))

# Weak-GPS clock-in proposals: office-hours readings must add up to at least
# this many minutes at work before a clock-in is proposed for review.
WEAK_GPS_MIN_MINUTES = int(os.environ.get('WEAK_GPS_MIN_MINUTES', '60'))
OFFICE_HOURS_START = os.environ.get('OFFICE_HOURS_START', '08:30')
OFFICE_HOURS_END = os.environ.get('OFFICE_HOURS_END', '17:30')

# Street routing sends staff coordinates to the configured OSRM server.
# Keep it off unless the organisation has chosen and approved a routing
# server; use a self-hosted OSRM instance to keep coordinates in-house.
LOCATION_ROUTING_ENABLED = os.environ.get(
    'LOCATION_ROUTING_ENABLED', '0'
).strip().lower() not in ('0', 'false', 'no', 'off')
LOCATION_ROUTING_BASE_URL = os.environ.get(
    'LOCATION_ROUTING_BASE_URL', ''
)
# OSRM profile. The public demo only has 'driving'; a self-hosted server can
# offer 'foot' / 'walking' or a custom profile.
LOCATION_ROUTING_PROFILE = os.environ.get('LOCATION_ROUTING_PROFILE', 'driving')
LOCATION_ROUTING_TIMEOUT = float(os.environ.get('LOCATION_ROUTING_TIMEOUT', '6'))
# Total time the map endpoint may spend routing one request. Anything not
# done by then falls back to the fitted curve (and is cached for the next
# visit), so a slow or unreachable routing server never blocks the page.
LOCATION_ROUTING_REQUEST_BUDGET = float(
    os.environ.get('LOCATION_ROUTING_REQUEST_BUDGET', '10')
)
LOCATION_ROUTING_LABEL = os.environ.get('LOCATION_ROUTING_LABEL', 'OpenStreetMap routing')

# ==================================================
# STATIC FILES CONFIGURATION
# ==================================================

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Ensure the media directory exists (required for file uploads in production)
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

# Additional locations of static files
STATICFILES_DIRS = [
    # BASE_DIR / 'static',  # Uncomment if you have a static folder
]

# WhiteNoise configuration for efficient static file serving
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'
# Cache hashed static assets for 1 year (immutable)
WHITENOISE_MAX_AGE = 31536000
# Enable Brotli compression when available (falls back to gzip)
WHITENOISE_USE_FINDERS = False

# ==================================================
# DEFAULT PRIMARY KEY FIELD TYPE
# ==================================================

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ==================================================
# JAVA MICROSERVICE URLS
# ==================================================
# URL of the Bank-Recon Spring Boot service (App 3)
# Override via BANK_RECON_SERVICE_URL env var in production.
BANK_RECON_SERVICE_URL = os.environ.get(
    'BANK_RECON_SERVICE_URL', 'http://localhost:8081'
)

# Shared secret Django sends as `Authorization: Token <value>` when calling
# the Bank-Recon service's ingest-and-match endpoint. Must match the
# DJANGO_INTERNAL_SERVICE_TOKEN env var configured on the Java service
# (see application.yml: django.internal.service-token).
INTERNAL_SERVICE_TOKEN = os.environ.get('INTERNAL_SERVICE_TOKEN', '')

# How many days on either side of a reconciliation's own date the matching
# candidate pool (both bank transactions and ERP payments) is widened to —
# postings lag in both directions, so a repayment collected on day X may
# not clear the bank (or get logged in the ERP) until several days later.
RECONCILIATION_MATCH_WINDOW_DAYS = int(os.environ.get('RECONCILIATION_MATCH_WINDOW_DAYS', 7))

# How many days a ReconciliationException may sit unresolved before
# escalate_aging_reconciliation_exceptions (banks/tasks.py) auto-flags it
# high-priority, regardless of exception_type — only bank_only/erp_only
# start high-priority; amount_diff and anything simply neglected past this
# threshold otherwise never surfaces on its own.
RECONCILIATION_EXCEPTION_AGING_DAYS = int(os.environ.get('RECONCILIATION_EXCEPTION_AGING_DAYS', 3))

# A director resolving an exception at/above this amount needs a second
# director's confirmation before it actually closes (see
# ReconciliationException.requires_dual_approval_to_resolve) — mirrors
# BankTransfer's dual_approval_threshold pattern. Excludes "perfect match"
# exceptions, which are already branch-manager-resolvable with no director
# at all. Decimal (not int) since it's compared directly against
# DecimalField amounts.
from decimal import Decimal as _Decimal
RECONCILIATION_EXCEPTION_DUAL_APPROVAL_THRESHOLD = _Decimal(
    os.environ.get('RECONCILIATION_EXCEPTION_DUAL_APPROVAL_THRESHOLD', '3000')
)

# A wrong-customer disbursement correction (LoanDisbursementCorrection) may
# only be REQUESTED within this many days of the original loan's disbursement
# date. Keeps the feature usable for genuine same-week data-entry slips
# without turning it into a general-purpose "undo any old loan" tool — an
# old, seasoned loan should go through write-off/restructure instead, not a
# reversal. Checked both at request time and again at second-approval/
# execute time (see LoanDisbursementCorrection.clean() and ._execute()).
LOAN_DISBURSEMENT_CORRECTION_WINDOW_DAYS = int(
    os.environ.get('LOAN_DISBURSEMENT_CORRECTION_WINDOW_DAYS', '7')
)

# A wrong-customer disbursement correction (LoanDisbursementCorrection) may
# only be requested within this many days of the loan's ORIGINAL disbursement
# date. Keeps the feature scoped to genuine same-week data-entry slips rather
# than becoming a general-purpose "unwind any loan" tool long after
# repayments and reporting have moved on.
LOAN_DISBURSEMENT_CORRECTION_WINDOW_DAYS = int(
    os.environ.get('LOAN_DISBURSEMENT_CORRECTION_WINDOW_DAYS', '7')
)

# ==================================================
# DRF SPECTACULAR (API DOCUMENTATION)
# ==================================================

SPECTACULAR_SETTINGS = {
    'TITLE': 'Phoenix ERP API',
    'DESCRIPTION': 'Complete ERP system API documentation',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'SWAGGER_UI_SETTINGS': {
        'persistAuthorization': True,
        'deepLinking': True,
        'displayOperationId': True,
        'filter': True,
        'supportedSubmitMethods': ['get', 'post', 'put', 'patch', 'delete'],
    },
    'COMPONENT_SPLIT_REQUEST': True,
    'SCHEMA_PATH_PREFIX': r'/api/',
    'SERVERS': [
        {'url': 'http://localhost:8000', 'description': 'Development server'},
    ] if DEBUG else [
        {'url': 'https://api.erp.krystartrust.ng', 'description': 'Production server'},
        {'url': 'http://localhost:8000', 'description': 'Development server'},
    ],
    # Commented out - causing TypeError with DeferredAttribute
    # 'ENUM_NAME_OVERRIDES': {
    #     # Status field enum overrides
    #     'TicketStatusEnum': 'tickets.models.Ticket.status',
    #     ...
    # },
}

# ==================================================
# AUTOMATIONS CONFIGURATION
# ==================================================

AUTOMATIONS = {
    "ALLOW_UNSAFE_INTERNAL_ACTIONS": False,
    "ALLOWED_INTERNAL_ACTIONS": {
        "send_email": "phoenix.actions.send_email",
        # Add more allowed actions here
    },
    "CELERY_TASK_RETRY_COUNT": 3,
    "EXTERNAL_API_TIMEOUT": 30,
}

# ==================================================
# CELERY CONFIGURATION
# ==================================================

CELERY_BROKER_URL = os.environ.get('CELERY_BROKER_URL', 'redis://localhost:6379/0')
# Task results are persisted to the DB (via django_celery_results) rather than
# Redis, so scheduled-task run history can be queried for the "Scheduled Jobs"
# admin page instead of disappearing with the broker.
CELERY_RESULT_BACKEND = 'django-db'
CELERY_RESULT_EXTENDED = True
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 30 * 60  # 30 minutes
CELERY_TASK_SOFT_TIME_LIMIT = 25 * 60  # 25 minutes (soft limit before hard limit)
CELERY_WORKER_MAX_TASKS_PER_CHILD = 1000  # Restart worker after 1000 tasks
CELERY_WORKER_PREFETCH_MULTIPLIER = 4
CELERY_TASK_ACKS_LATE = True  # Tasks acknowledged after execution
CELERY_TASK_REJECT_ON_WORKER_LOST = True

# Celery Beat Schedule (Phase 2B: Auto-escalation)
from celery.schedules import crontab

CELERY_BEAT_SCHEDULE = {
    # Staff location log: summarise and delete days older than
    # LOCATION_LOG_RETENTION_DAYS (02:40 UTC = 03:40 Lagos).
    'purge-old-location-log': {
        'task': 'hr.tasks.purge_old_location_log',
        'schedule': crontab(minute=40, hour=2),
    },
    # Weak-GPS clock-ins: propose from the day's readings and notify
    # reviewers just after office hours (16:45 UTC = 17:45 Lagos).
    'weak-gps-end-of-day': {
        'task': 'hr.tasks.weak_gps_end_of_day',
        'schedule': crontab(minute=45, hour=16),
    },
    # Anyone still clocked in from yesterday: propose a clock-out at their
    # last reading near the office (06:00 UTC = 07:00 Lagos; run the next
    # morning so people working late aren't proposed out at their desks).
    'missing-clock-outs': {
        'task': 'hr.tasks.missing_clock_outs',
        'schedule': crontab(minute=0, hour=6),
    },
    # Mark yesterday's (and any missed day's) no-shows absent
    # (23:30 UTC = 00:30 Lagos). Also registered by jobs/0005.
    'mark-absences': {
        'task': 'hr.tasks.mark_absences',
        'schedule': crontab(minute=30, hour=23),
    },
    'check-approval-timeouts': {
        'task': 'automations.tasks.check_approval_timeouts',
        'schedule': crontab(minute=0),  # Every hour at :00
        'options': {
            'expires': 3600,  # Task expires after 1 hour
        }
    },
    'process-expired-permission-overrides': {
        'task': 'permissions.tasks.process_expired_permission_overrides',
        'schedule': crontab(minute=0),  # Every hour at :00
        'options': {
            'expires': 3600,
        }
    },
    'send-permission-expiry-warnings': {
        'task': 'permissions.tasks.send_expiry_warning_notifications',
        'schedule': crontab(minute=0),  # Every hour at :00
        'options': {
            'expires': 3600,
        }
    },

    # ── Savings: post monthly interest on regular SavingsAccounts ──────────
    # 1st of each month @ 02:00 WAT (UTC+1; run at 01:00 UTC to account for WAT)
    'post-monthly-savings-interest': {
        'task': 'savings.tasks.post_monthly_savings_interest',
        'schedule': crontab(minute=0, hour=1, day_of_month=1),
        'options': {
            'expires': 7200,  # Give 2 hours to complete before expiry
        }
    },

    # ── Savings: credit 6% interest to matured (3-month) Smart Savings ─────
    # Daily @ 04:00 WAT (03:00 UTC) — after the loan status run so it doesn't
    # contend for DB/worker capacity with the 01:00 UTC job.
    'apply-smart-savings-interest': {
        'task': 'savings.tasks.apply_smart_savings_interest',
        'schedule': crontab(minute=0, hour=3),
        'options': {
            'expires': 7200,
        }
    },

    # ── Assets: post monthly depreciation for all active FixedAssets ───────
    # 1st of each month @ 03:00 WAT (02:00 UTC)
    'post-monthly-asset-depreciation': {
        'task': 'assets.tasks.post_monthly_depreciation',
        'schedule': crontab(minute=0, hour=2, day_of_month=1),
        'options': {
            'expires': 7200,
        }
    },

    # ── Loans: daily arrears/risk/interest-suspension/penalty update ───────
    # Every day @ 02:00 WAT (01:00 UTC). Do not also schedule
    # loans.tasks.apply_daily_loan_penalties or loans.tasks.update_all_loan_arrears
    # — they duplicate/conflict with the per-installment penalty and arrears
    # logic this task already runs (see loans/tasks.py module docstring).
    'update-loan-status-daily': {
        'task': 'loans.tasks.update_loan_status_task',
        'schedule': crontab(minute=0, hour=1),
        'options': {
            'expires': 7200,
        }
    },

    # ── SaaS billing subscription tasks ─────────────────────────────────────
    'check-subscription-reminders': {
        'task': 'accounts.tasks.check_subscription_reminders',
        'schedule': crontab(hour=8, minute=0),  # Daily at 8 AM
    },
    'check-overdue-subscriptions': {
        'task': 'accounts.tasks.check_overdue_subscriptions',
        'schedule': crontab(hour=1, minute=0),  # Daily at 1 AM
    },
    'generate-monthly-invoices': {
        'task': 'accounts.tasks.generate_monthly_invoices',
        'schedule': crontab(hour=0, minute=0),  # Daily at midnight
    },
    'track-subscription-usage': {
        'task': 'accounts.tasks.track_subscription_usage',
        'schedule': crontab(minute=0, hour='*/6'),  # Every 6 hours
    },

    # ── HR payroll automation ────────────────────────────────────────────────
    'auto-generate-monthly-payroll': {
        'task': 'hr.tasks.auto_generate_monthly_payroll',
        'schedule': crontab(hour=0, minute=0, day_of_month=27),  # 27th of every month at midnight
    },

    # ── Daily collection workflow — 10 AM WAT grace-period notification ────
    # Notifies supervisors of any unreconciled sheets where the officer's till
    # is still non-zero.
    'notify-unreconciled-collection-sheets': {
        'task': 'cash_management.tasks.notify_unreconciled_sheets',
        'schedule': crontab(hour=9, minute=0),  # 09:00 UTC = 10:00 WAT (Africa/Lagos UTC+1)
    },

    # ── Bank reconciliation: recover tasks lost to a worker restart ────────
    # A deploy recreating celery_worker mid-flight (most commonly, while a
    # just-uploaded statement's tasks are still being dispatched) leaves a
    # DailyReconciliation stuck at status='processing' forever with nothing
    # to ever retry it. See banks/tasks.py's requeue_stuck_reconciliations
    # docstring for why this can't be caught from inside the task itself.
    'requeue-stuck-reconciliations': {
        'task': 'banks.tasks.requeue_stuck_reconciliations',
        'schedule': crontab(minute='*/15'),
        'options': {
            'expires': 600,
        }
    },

    # ── Bank reconciliation: escalate exceptions neglected past the aging
    # threshold (RECONCILIATION_EXCEPTION_AGING_DAYS) to high-priority ──────
    # Daily @ 10:00 WAT (09:00 UTC) — after the collection-sheet reconciliation
    # notification at the same hour, so both daily reconciliation nudges land together.
    'escalate-aging-reconciliation-exceptions': {
        'task': 'banks.tasks.escalate_aging_reconciliation_exceptions',
        'schedule': crontab(hour=9, minute=5),
        'options': {
            'expires': 3600,
        }
    },

    # ── Treasury: daily digest of upcoming branch shares / bank instalments / savings
    # payouts, and blocked loans that can now be approved. 07:00 UTC = 08:00 WAT. ──
    'daily-liquidity-watch': {
        'task': 'treasury.tasks.daily_liquidity_watch',
        'schedule': crontab(hour=7, minute=0),
        'options': {
            'expires': 3600,
        }
    },

    # ── Expenses: release auto-amortizing prepayments (e.g. rent) to expense,
    # one journal per passed month-end. Daily @ 02:30 UTC (03:30 WAT). ──
    'post-due-prepaid-amortizations': {
        'task': 'expenses.tasks.post_due_prepaid_amortizations',
        'schedule': crontab(hour=2, minute=30),
        'options': {
            'expires': 7200,
        }
    },
}

# ==================================================
# EMAIL CONFIGURATION
# ==================================================

EMAIL_BACKEND = os.environ.get(
    'EMAIL_BACKEND',
    'django.core.mail.backends.console.EmailBackend' if DEBUG else 'django.core.mail.backends.smtp.EmailBackend'
)
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True') == 'True'
EMAIL_USE_SSL = os.environ.get('EMAIL_USE_SSL', 'False') == 'True'
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'noreply@phoenixerp.com')
SERVER_EMAIL = os.environ.get('SERVER_EMAIL', DEFAULT_FROM_EMAIL)
EMAIL_TIMEOUT = 10  # Seconds

# ==================================================
# TELEGRAM BOT NOTIFICATIONS
# ==================================================
# Bot token from @BotFather; chat_id is the directors/BM group's chat id
# (add the bot to the group, then call getUpdates to read it off).
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')
TELEGRAM_CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID', '')

# ==================================================
# LOGGING CONFIGURATION
# ==================================================

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': str(BASE_DIR / 'logs' / 'django.log'),
            'maxBytes': 1024 * 1024 * 10,  # 10 MB
            'backupCount': 10,
            'formatter': 'verbose',
            'encoding': 'utf-8',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
        # Without this, banks.parsers' logger.warning() calls for skipped
        # statement rows fall through to the root logger — console only,
        # not the persistent file — so they're lost the moment the
        # container restarts, with no way to retroactively confirm whether
        # a real transaction was silently dropped during parsing.
        'banks': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

(BASE_DIR / 'logs').mkdir(exist_ok=True)

# ==================================================
# CACHE CONFIGURATION
# ==================================================

# Use dummy cache for tests, and for local DEBUG development, so nobody
# needs a Redis server running locally just to log in — DRF's login
# throttling reads/writes the cache on every request, so without this,
# runserver 500s on every request the moment Redis isn't reachable.
# Production (DEBUG=False) always uses real Redis. Set FORCE_REDIS_CACHE=1
# to opt into Redis locally too (e.g. to test throttling shared across
# multiple worker processes, which LocMemCache can't do).
if 'test' in sys.argv:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'test-cache',
        }
    }
    SESSION_ENGINE = 'django.contrib.sessions.backends.db'
elif DEBUG and not os.environ.get('FORCE_REDIS_CACHE'):
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'dev-cache',
        }
    }
    SESSION_ENGINE = 'django.contrib.sessions.backends.db'
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': os.environ.get('REDIS_URL', 'redis://localhost:6379/1'),
            'KEY_PREFIX': 'phoenix',
            'TIMEOUT': 300,  # 5 minutes default
        }
    }
    # Use database sessions instead of cache to avoid Redis connection issues
    SESSION_ENGINE = 'django.contrib.sessions.backends.db'

# ==================================================
# CHANNELS / WEBSOCKET CONFIGURATION
# ==================================================

ASGI_APPLICATION = 'phoenix.asgi.application'

# Same DEBUG-branching rationale as CACHES above: don't require a local
# Redis server just to run the dev server. InMemoryChannelLayer only works
# within a single process, which is exactly what `manage.py runserver` is.
if 'test' in sys.argv or (DEBUG and not os.environ.get('FORCE_REDIS_CACHE')):
    CHANNEL_LAYERS = {
        'default': {
            'BACKEND': 'channels.layers.InMemoryChannelLayer',
        }
    }
else:
    # Distinct Redis DB index from the cache (/1) and Celery broker (/0) to
    # keep keyspaces from colliding — same Redis instance, different logical
    # database. Derived from REDIS_URL (already set by docker-compose.yml
    # for the cache above) rather than a new required env var.
    _cache_redis_url = os.environ.get('REDIS_URL', 'redis://localhost:6379/1')
    _channel_layer_redis_url = _cache_redis_url.rsplit('/', 1)[0] + '/2'
    CHANNEL_LAYERS = {
        'default': {
            'BACKEND': 'channels_redis.core.RedisChannelLayer',
            'CONFIG': {
                'hosts': [_channel_layer_redis_url],
            },
        }
    }

# ==================================================
# ADMINS & MANAGERS
# ==================================================

ADMINS = [
    ('Admin', os.environ.get('ADMIN_EMAIL', 'admin@phoenixerp.com')),
]
MANAGERS = ADMINS

# ==================================================
# FILE UPLOAD SETTINGS
# ==================================================

# Uploads above this size are streamed to a temporary file on disk instead
# of being held in worker RAM for the whole request (Django's default).
# Was 10MB, which kept every document upload (limit 8MB) fully in memory.
FILE_UPLOAD_MAX_MEMORY_SIZE = int(2.5 * 1024 * 1024)  # 2.5 MB
# Non-file request body (JSON, form fields) — does not include uploaded files.
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # 10 MB
DATA_UPLOAD_MAX_NUMBER_FIELDS = 1000

# ==================================================
# ENVIRONMENT INDICATOR
# ==================================================

print(f"""
================================================
  Phoenix ERP Configuration                     
================================================
  DEBUG: {DEBUG}                                    
  Database: {DATABASES['default']['NAME']}
  Host: {DATABASES['default']['HOST']}
  Allowed Hosts: {', '.join(ALLOWED_HOSTS[:2])}...
  Celery Broker: {CELERY_BROKER_URL[:30]}...
================================================
""")
