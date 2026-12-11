"""Worker hooks for controlled failures and ordering in integration tests."""

from __future__ import annotations

from functools import wraps
from typing import TYPE_CHECKING, Any

from celery import current_task, signals

from tests.async_integration.support import (
    InjectedTaskError,
    control_root,
    matching_controls,
    wait_for,
    write_json,
)

if TYPE_CHECKING:
    from collections.abc import Callable


def _gated_call(target: str, keyword: str, original: Callable) -> Callable:
    @wraps(original)
    def run(*args, **kwargs):
        key = args[0] if args else kwargs[keyword]
        for directory, config in matching_controls(target, key):
            # Only the first matching invocation claims each gate.
            try:
                (directory / 'claimed').mkdir()
            except FileExistsError:
                continue

            request = current_task.request
            write_json(directory / 'arrived.json', {'attempt': f'{request.id}-{request.retries}'})
            mode = config['mode']
            if mode != 'observe':
                release = directory / 'released'
                wait_for(release.exists, description=f'test to release {target}', timeout=60)
            if mode == 'fail':
                raise InjectedTaskError(f'Integration test failure at {target}')

        return original(*args, **kwargs)

    return run


@signals.worker_init.connect
def _install_task_gates(**kwargs):
    from dandiapi.api.services.publish import audit
    from dandiapi.api.tasks import scheduled
    from dandiapi.zarr import tasks as zarr_tasks

    # Patch where the production caller looks up the function.
    callsites = [
        (
            audit,
            'publish_dandiset',
            'dandiapi.api.services.publish.audit.publish_dandiset',
            'dandiset',
        ),
        (
            scheduled,
            'version_aggregate_assets_summary',
            'dandiapi.api.tasks.scheduled.version_aggregate_assets_summary',
            'version',
        ),
        (zarr_tasks, 'yield_files_s3', 'dandiapi.zarr.tasks.yield_files_s3', 'prefix'),
    ]
    for parent, attribute, target, keyword in callsites:
        setattr(parent, attribute, _gated_call(target, keyword, getattr(parent, attribute)))


@signals.task_postrun.connect
def _record_task_outcome(task_id: str, task, state: str, retval: Any, **kwargs):
    attempt = control_root() / 'tasks' / f'{task_id}-{task.request.retries}'
    failure = type(retval) if isinstance(retval, BaseException) else None
    write_json(
        attempt / 'outcome.json',
        {
            'state': state,
            'failure_type': f'{failure.__module__}.{failure.__qualname__}' if failure else None,
            'error': str(retval) if failure else None,
        },
    )


@signals.before_task_publish.connect
def _record_publication(sender: str, headers: dict, body: tuple, **kwargs):
    # Register before delivery so a fast child cannot finish before its entry exists.
    attempt = control_root() / 'tasks' / f'{headers["id"]}-{headers["retries"]}'
    attempt.mkdir(exist_ok=True)
    args, task_kwargs, _ = body
    match = args[0] if args else task_kwargs.get('version_id')
    write_json(attempt / 'request.json', {'task': sender, 'argument': str(match)})
