FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

WORKDIR /archive
ENV UV_PROJECT_ENVIRONMENT=/opt/archive-env \
    PATH="/opt/archive-env/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-install-project --no-default-groups --extra development --group test
RUN mkdir -p /control/results /control/tasks && chown -R 65534:65534 /control
COPY dandiapi ./dandiapi
COPY tests ./tests
COPY manage.py ./
RUN mkdir staticfiles && chown 65534:65534 staticfiles
USER 65534:65534
