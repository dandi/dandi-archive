from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


class InjectedTaskError(Exception):
    """A deliberate exception raised by the integration worker."""


def wait_for[T](probe: Callable[[], T], *, description: str, timeout: float = 30) -> T:
    """Poll for a truthy result until the deadline."""
    deadline = time.monotonic() + timeout
    while True:
        result = probe()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise TimeoutError(f'Timed out waiting for {description}')
        time.sleep(0.05)


def control_root() -> Path:
    return Path(os.environ['DANDI_ASYNC_CONTROL_DIR'])


def write_json(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_suffix(f'.{uuid4().hex}.tmp')
    temporary.write_text(json.dumps(value))
    temporary.replace(path)


def matching_controls(target: str, match: Any) -> Iterator[tuple[Path, dict]]:
    match = str(getattr(match, 'pk', match))
    for request in control_root().glob('*/request.json'):
        directory = request.parent
        if (directory / 'closed').exists():
            continue
        config = json.loads(request.read_text())
        if (config['target'], config['match']) == (target, match):
            yield directory, config


@dataclass(frozen=True)
class TaskGate:
    directory: Path
    target: str

    def wait(self) -> str:
        arrived = self.directory / 'arrived.json'
        wait_for(arrived.exists, description=f'worker to reach {self.target}')
        return json.loads(arrived.read_text())['attempt']

    def release(self) -> None:
        (self.directory / 'released').touch()

    def _outcome(self) -> dict:
        return wait_for_attempt(control_root() / 'tasks' / self.wait())

    def outcome(self) -> str:
        return self._outcome()['state']

    def failure_type(self) -> str | None:
        return self._outcome()['failure_type']


@contextmanager
def task_gate(target: str, *, match: int | str, mode: str = 'pause') -> Iterator[TaskGate]:
    if mode not in {'pause', 'fail', 'observe'}:
        raise ValueError(f'Unsupported task gate mode: {mode}')
    directory = control_root() / uuid4().hex
    directory.mkdir()
    write_json(directory / 'request.json', {'target': target, 'match': str(match), 'mode': mode})
    try:
        yield TaskGate(directory, target)
    finally:
        (directory / 'released').touch()
        (directory / 'closed').touch()


def wait_for_tasks() -> None:
    """Wait for published tasks and any descendants they dispatch before returning."""
    tasks = control_root() / 'tasks'
    checked = set()
    while pending := set(tasks.iterdir()) - checked:
        for task in pending:
            wait_for_attempt(task)
        checked.update(pending)


def wait_for_attempt(task: Path) -> dict:
    finished = task / 'outcome.json'
    wait_for(finished.exists, description=f'task {task.name} to finish')
    outcome = json.loads(finished.read_text())
    injected = f'{InjectedTaskError.__module__}.{InjectedTaskError.__qualname__}'
    if outcome['state'] == 'FAILURE' and outcome['failure_type'] != injected:
        raise AssertionError(f'Unexpected worker failure in {task.name}: {outcome}')
    return outcome


def published_attempts(target: str, *, match: int) -> Iterator[Path]:
    for request in (control_root() / 'tasks').glob('*/request.json'):
        if json.loads(request.read_text()) == {'task': target, 'argument': str(match)}:
            yield request.parent
