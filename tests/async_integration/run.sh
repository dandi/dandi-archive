#!/usr/bin/env bash
set -euo pipefail

# Use Docker's native platform; inherited cross-build overrides can select an
# incompatible RabbitMQ image. This does not change the caller's environment.
unset DOCKER_DEFAULT_PLATFORM
DANDI_BROKER_PLATFORM=$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')
export DANDI_BROKER_PLATFORM

suite_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# Run each invocation in a dedicated Docker network with no published ports.
export COMPOSE_PROJECT_NAME="dandi-async-$(date +%s)-$$"
compose=(docker compose --env-file /dev/null --file "$suite_dir/compose.yml")

cleanup() {
  status=$?
  trap - EXIT
  set +e
  if ((status != 0)); then
    "${compose[@]}" logs --no-color
  fi
  "${compose[@]}" down --volumes --remove-orphans
  cleanup_status=$?
  docker image rm "${COMPOSE_PROJECT_NAME}-archive" >/dev/null 2>&1
  if ((status == 0)); then
    status=$cleanup_status
  fi
  if ((status == 0)); then
    printf '\nAsync integration run PASSED (exit 0).\n'
  else
    printf '\nAsync integration run FAILED (exit %s).\n' "$status" >&2
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"${compose[@]}" build worker
"${compose[@]}" up -d --wait --wait-timeout 120 postgres rabbitmq minio
"${compose[@]}" run --rm --no-deps -T runner bash -c \
  'python manage.py migrate --noinput && python manage.py createcachetable'
"${compose[@]}" up -d --no-deps worker
"${compose[@]}" run --rm --no-deps -T runner \
  python -m pytest -p no:cacheprovider -c tests/async_integration/pytest.ini tests/async_integration "$@"
