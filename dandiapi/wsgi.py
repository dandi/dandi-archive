from __future__ import annotations

from datetime import timedelta
import logging
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.db.backends.signals import connection_created

if TYPE_CHECKING:
    from django.db.backends.base.base import BaseDatabaseWrapper

logger = logging.getLogger(__name__)

# When a gunicorn worker is killed for exceeding the request timeout, the database keeps running
# that worker's statement to completion. So, have the database cancel statements before then, which
# also lets the request fail with an actual response.
STATEMENT_TIMEOUT = timedelta(seconds=10)


def _set_statement_timeout(connection: BaseDatabaseWrapper, **kwargs: Any) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            'SET statement_timeout = %s', [int(STATEMENT_TIMEOUT.total_seconds() * 1000)]
        )


# This module is only loaded by processes which serve web requests (gunicorn and runserver), so
# tasks, migrations, and management commands are unaffected.
connection_created.connect(_set_statement_timeout)

application = get_wsgi_application()


# Run this after get_wsgi_application() so that logging is configured
if STATEMENT_TIMEOUT >= settings.DANDI_REQUEST_TIMEOUT:
    logger.warning(
        'The database statement timeout (%d seconds) is not less than the request timeout '
        '(%d seconds), so workers may be killed while their statements continue to run.',
        STATEMENT_TIMEOUT.total_seconds(),
        settings.DANDI_REQUEST_TIMEOUT.total_seconds(),
    )
