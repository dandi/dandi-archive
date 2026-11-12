from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
import sys
from typing import TYPE_CHECKING, cast
from urllib.parse import urlunparse

from corsheaders.defaults import default_headers
import django_stubs_ext
from environ import Env

from resonant_settings.allauth import *
from resonant_settings.celery import *
from resonant_settings.django import *
from resonant_settings.django_extensions import *
from resonant_settings.logging import *
from resonant_settings.oauth_toolkit import *
from resonant_settings.rest_framework import *

if TYPE_CHECKING:
    from typing import Any
    from urllib.parse import ParseResult

django_stubs_ext.monkeypatch()

env = Env()

BASE_DIR = Path(__file__).resolve(strict=True).parent.parent.parent

ROOT_URLCONF = 'dandiapi.urls'

WSGI_APPLICATION = 'dandiapi.wsgi.application'

INSTALLED_APPS = [
    # Install local apps first, to ensure any overridden resources are found first
    'dandiapi.api.apps.ApiConfig',
    'dandiapi.search.apps.SearchConfig',
    'dandiapi.zarr.apps.ZarrConfig',
    # Apps with overrides
    'auth_style',
    'resonant_settings.allauth_support',
    # Everything else
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'corsheaders',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.humanize',
    'django.contrib.messages',
    'django.contrib.postgres',
    'django.contrib.sessions',
    'django.contrib.sites',
    'django.contrib.staticfiles',
    'django_extensions',
    'django_filters',
    'drf_yasg',
    'guardian',
    'oauth2_provider',
    'resonant_utils',
    'rest_framework',
    'rest_framework.authtoken',
    's3_file_field',
]

MIDDLEWARE = [
    # Reject blocked clients first, so they consume as little as possible
    'dandiapi.api.middleware.BlockedUserAgentMiddleware',
    # CorsMiddleware must be added before other response-generating middleware,
    # so it can potentially add CORS headers to those responses too.
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    # WhiteNoiseMiddleware must be directly after SecurityMiddleware
    'whitenoise.middleware.WhiteNoiseMiddleware',
    # GZipMiddleware can be after WhiteNoiseMiddleware, as WhiteNoise performs its own compression
    'django.middleware.gzip.GZipMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    # Add username middleware after authentication to capture username for gunicorn access logs
    'dandiapi.api.middleware.GunicornUsernameMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.contrib.sites.middleware.CurrentSiteMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
]

# Internal datetimes are timezone-aware, so this only affects rendering and form input
TIME_ZONE = 'UTC'

DATABASES = {
    'default': {
        **env.db_url('DJANGO_DATABASE_URL', engine='django.db.backends.postgresql'),
        'CONN_MAX_AGE': timedelta(minutes=10).total_seconds(),
    },
}
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

STORAGES: dict[str, dict[str, Any]] = {
    # Inject the "default" storage in particular run configurations
    'staticfiles': {
        # CompressedManifestStaticFilesStorage does not work properly with drf-
        # https://github.com/axnsan12/drf-yasg/issues/761
        'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage',
    },
}

STATIC_ROOT = BASE_DIR / 'staticfiles'
# Django staticfiles auto-creates any intermediate directories, but do so here to prevent warnings.
STATIC_ROOT.mkdir(exist_ok=True)

# Django's docs suggest that STATIC_URL should be a relative path,
# for convenience serving a site on a subpath.
STATIC_URL = 'static/'

CORS_ALLOWED_ORIGINS: list[str] = env.list('DJANGO_CORS_ALLOWED_ORIGINS', cast=str, default=[])
CORS_ALLOWED_ORIGIN_REGEXES: list[str] = env.list(
    'DJANGO_CORS_ALLOWED_ORIGIN_REGEXES', cast=str, default=[]
)

# Needed for Sentry Performance to work in frontend
CORS_ALLOW_HEADERS = (*default_headers, 'baggage', 'sentry-trace')

# Registration will occur via GitHub, which already verifies email addresses.
ACCOUNT_EMAIL_VERIFICATION = 'none'
# Don't require a POST request to initiate a GitHub login
# https://github.com/pennersr/django-allauth/blob/HEAD/ChangeLog.rst#backwards-incompatible-changes-2
SOCIALACCOUNT_LOGIN_ON_GET = True

# Allow staging to support Netlify branch deploy previews
OAUTH2_PROVIDER['ALLOW_URI_WILDCARDS'] = env.bool(
    'DJANGO_OAUTH2_ALLOW_URI_WILDCARDS', default=False
)

AUTHENTICATION_BACKENDS += ['guardian.backends.ObjectPermissionBackend']

# Override the three authentication classes we use in order to
# include the username in the access logs
REST_FRAMEWORK['DEFAULT_AUTHENTICATION_CLASSES'] = [
    'dandiapi.api.middleware.LoggingOAuth2Authentication',
    'dandiapi.api.middleware.LoggingSessionAuthentication',
    'dandiapi.api.middleware.LoggingTokenAuthentication',
]
REST_FRAMEWORK['DEFAULT_PERMISSION_CLASSES'] += ['dandiapi.api.permissions.IsApprovedOrReadOnly']
REST_FRAMEWORK['DEFAULT_PAGINATION_CLASS'] = 'dandiapi.api.views.pagination.DandiPagination'
REST_FRAMEWORK['EXCEPTION_HANDLER'] = 'dandiapi.drf_utils.rewrap_django_core_exceptions'

# Throttling configuration
# TODO: Uncomment once throttling is re-enabled
# REST_FRAMEWORK['DEFAULT_THROTTLE_CLASSES'] = [
#     'rest_framework.throttling.AnonRateThrottle',
# ]

# By default, set request rate limit to a very high number, effectively disabling it.
# This is done to preserve the rate limiting behavior between dev and prod,
# without actually impeding developer experience.
REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'] = {
    'anon': f'{sys.maxsize}/minute',
}

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': 'dandi_cache_table',
    }
}

REST_FRAMEWORK_EXTENSIONS = {'DEFAULT_PARENT_LOOKUP_KWARG_NAME_PREFIX': ''}

# Clearing out the stock `SWAGGER_SETTINGS` variable causes a Django login
# button to appear in Swagger, along with a spurious "authorize" button that
# doesn't work. This at least enables us to authorize to the Swagger page on
# the spot, which is quite useful.
SWAGGER_SETTINGS = {
    'DEFAULT_AUTO_SCHEMA_CLASS': 'dandiapi.swagger.DANDISwaggerAutoSchema',
    'USE_COMPAT_RENDERERS': False,
}


# The CloudAMQP connection was dying, using the heartbeat should keep it alive
CELERY_BROKER_HEARTBEAT = 20
# Allow this to be configurable, but keep the default as the number of CPU cores
CELERY_WORKER_CONCURRENCY: int | None = env.int('DJANGO_CELERY_WORKER_CONCURRENCY', default=None)
# Work around https://github.com/celery/kombu/issues/2237
CELERY_WORKER_ENABLE_REMOTE_CONTROL = False

_dandi_log_level: str = env.str('DJANGO_DANDI_LOG_LEVEL', default='INFO')
# Configure the logging level on all DANDI loggers.
logging.getLogger('dandiapi').setLevel(_dandi_log_level)

DANDI_ZARR_PREFIX_NAME: str = env.str('DJANGO_DANDI_ZARR_PREFIX_NAME', default='zarr')
# The IAM role that is assumed to issue temporary S3 credentials for uploading to a zarr.
# If this is unset, the zarr upload credentials endpoint is unavailable.
DANDI_ZARR_UPLOAD_ROLE_ARN: str | None = env.str('DJANGO_DANDI_ZARR_UPLOAD_ROLE_ARN', default=None)
# The lifetime of those credentials, in seconds. This cannot exceed the role's maximum session
# duration.
DANDI_ZARR_UPLOAD_CREDENTIALS_DURATION: int = env.int(
    'DJANGO_DANDI_ZARR_UPLOAD_CREDENTIALS_DURATION',
    default=int(timedelta(hours=1).total_seconds()),
)

# How long presigned zarr upload URLs remain valid. A zarr with unused (or superseded) upload URLs
# can't finish ingestion until they expire, so this is deliberately shorter than other presigned
# URLs, to bound that delay.
DANDI_ZARR_UPLOAD_URL_EXPIRATION: timedelta = timedelta(
    seconds=env.int('DJANGO_DANDI_ZARR_UPLOAD_URL_EXPIRATION', default=3600)
)

# How often to retry deferred zarr ingestion.
DANDI_DEFERRED_INGESTION_RETRY_INTERVAL: timedelta = timedelta(
    seconds=env.int('DJANGO_DANDI_DEFERRED_INGESTION_RETRY_INTERVAL', default=300)
)

# The longest that a web request may run for. This same environment variable (and default) is used
# by gunicorn.conf.py, which kills workers that exceed it.
DANDI_REQUEST_TIMEOUT: timedelta = timedelta(
    seconds=env.int('DJANGO_DANDI_REQUEST_TIMEOUT', default=15)
)


# Required environment variables
DANDI_WEB_APP_URL = urlunparse(cast('ParseResult', env.url('DJANGO_DANDI_WEB_APP_URL')))
DANDI_API_URL = urlunparse(cast('ParseResult', env.url('DJANGO_DANDI_API_URL')))
DANDI_JUPYTERHUB_URL = urlunparse(cast('ParseResult', env.url('DJANGO_DANDI_JUPYTERHUB_URL')))

# Make Django and Allauth redirects consistent, but both may be changed.
LOGIN_REDIRECT_URL = '/'
# After logging out of the API session, send the user back to the web app they came from.
ACCOUNT_LOGOUT_REDIRECT_URL = DANDI_WEB_APP_URL
# The web app logs out by navigating the browser to the logout URL (the API session lives in a
# cookie on the API origin, which JavaScript on the web app origin cannot clear), so don't require
# an intermediate confirmation page / POST.
ACCOUNT_LOGOUT_ON_GET = True

# These are not used by us directly, but are used by dandi-schema. Not including them would modify
# the archive's behavior, so we require they be set.
DANDI_INSTANCE_NAME = env.str('DJANGO_DANDI_INSTANCE_NAME')
DANDI_INSTANCE_IDENTIFIER = env.str('DJANGO_DANDI_INSTANCE_IDENTIFIER')
DANDI_DOI_API_PREFIX = env.str(
    'DJANGO_DANDI_DOI_API_PREFIX'
)  # This is used by us directly, but not in all circumstances

# Non-required environment variabless
_dandi_doi_api_url = cast('ParseResult | None', env.url('DJANGO_DANDI_DOI_API_URL', default=None))
DANDI_DOI_API_URL: str | None = urlunparse(_dandi_doi_api_url) if _dandi_doi_api_url else None
DANDI_DOI_API_USER: str | None = env.str('DJANGO_DANDI_DOI_API_USER', default=None)
DANDI_DOI_API_PASSWORD: str | None = env.str('DJANGO_DANDI_DOI_API_PASSWORD', default=None)
DANDI_DOI_PUBLISH: bool = env.bool('DJANGO_DANDI_DOI_PUBLISH', default=False)

DANDI_VALIDATION_JOB_INTERVAL: int = env.int('DJANGO_DANDI_VALIDATION_JOB_INTERVAL', default=60)

# Requests are rejected if their "User-Agent" contains any of these (case-insensitive) strings.
DANDI_BLOCKED_USER_AGENTS: list[str] = env.list(
    'DJANGO_DANDI_BLOCKED_USER_AGENTS', cast=str, default=[]
)

DANDI_AUTO_APPROVE_USERS = False

DANDI_DEV_EMAIL: str
DANDI_ADMIN_EMAIL: str
