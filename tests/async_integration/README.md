# Async worker regression tests

Run the backend CI job locally with Docker Compose:

```sh
tests/async_integration/run.sh
tests/async_integration/run.sh -k publication --runxfail
tests/async_integration/run.sh --count=4 --random-order --random-order-bucket=global
```

Each run starts a disposable PostgreSQL database, RabbitMQ broker, MinIO store,
and prefork Celery worker.
Tests commit their fixtures so the worker can see them.
Between tests the suite waits for dispatched work and clears the database.

To add a regression, create the records through an archive factory or API call.
For a scheduler bug, dispatch the real sweep and use `wait_for_tasks()` before
reading its final state.
If the bug requires a particular ordering or exception, use a fixture-specific
worker gate as in the publication and manifest tests.
Assert the outcome through the API, database, or stored manifest.

For an open bug, mark only its observed failure with strict `xfail(raises=...)`
and link the issue in the reason.
Use `--runxfail` to verify a fix, then remove the marker.
