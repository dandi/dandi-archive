from __future__ import annotations

import os

# Redefine these before importing the rest of the settings
os.environ['DJANGO_DATABASE_URL'] = os.environ['DATABASE_URL']
os.environ['DJANGO_CELERY_BROKER_URL'] = os.environ['CLOUDAMQP_URL']
os.environ['DJANGO_REDIS_URL'] = os.environ['REDIS_URL']
# Provided by https://github.com/ianpurvis/heroku-buildpack-version
os.environ['DJANGO_SENTRY_RELEASE'] = os.environ['SOURCE_VERSION']

from .production import *

# This needs to be set by the HTTPS terminating reverse proxy.
# Heroku and Render automatically set this.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Inform rate limiting that "X-Forwarded-For" should be trusted, as it's appended by Heroku.
ALLAUTH_TRUSTED_PROXY_COUNT = 1

# Identify clients by the address the router appends to "X-Forwarded-For", so the limit can't be
# evaded by sending that header.
REST_FRAMEWORK['NUM_PROXIES'] = 1

# Heroku Key-Value Store requires TLS, but uses a self-signed certificate.
CACHES['default']['OPTIONS'] = {'ssl_cert_reqs': None}
