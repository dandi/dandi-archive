from __future__ import annotations

import os

from dandiapi.settings.development import *  # noqa: F403

if os.environ.get('DANDI_ASYNC_INTEGRATION') != '1':
    raise RuntimeError('Use tests/async_integration/run.sh to start an isolated test stack')

DEBUG = False
ALLOWED_HOSTS = ['testserver', 'archive']

CELERY_IMPORTS = ('tests.async_integration.worker',)
CELERY_RESULT_BACKEND = 'file:///control/results'
CELERY_TASK_ALWAYS_EAGER = False
CELERY_TASK_EAGER_PROPAGATES = False
CELERY_WORKER_ENABLE_REMOTE_CONTROL = False
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
