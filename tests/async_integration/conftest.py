from __future__ import annotations

import shutil

from django.conf import settings
from django.core.management import call_command
import pytest

from dandiapi.api.doi import doi_configured
from tests.async_integration import worker  # noqa: F401 -- register publisher signals in pytest
from tests.async_integration.support import control_root, wait_for_tasks


@pytest.fixture(autouse=True)
def _isolated_committed_data(django_db_blocker):
    assert settings.SETTINGS_MODULE == 'tests.async_integration.settings'
    assert not settings.CELERY_TASK_ALWAYS_EAGER
    assert not doi_configured()
    # The runner migrates a disposable database before starting the worker.
    # A test transaction would hide fixture data from the worker.
    with django_db_blocker.unblock():
        try:
            yield
        finally:
            try:
                wait_for_tasks()
            except (AssertionError, TimeoutError) as exc:
                pytest.exit(str(exc), returncode=1)
            # Preserve IDs across scenarios so stored manifests cannot be reused.
            call_command('flush', interactive=False, reset_sequences=False, verbosity=0)
            for attempt in (control_root() / 'tasks').iterdir():
                shutil.rmtree(attempt)
