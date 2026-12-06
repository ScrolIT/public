# Build from summary-pipeline/ so the schemas in common/ can be copied:
#   docker build -f poller/Dockerfile -t scrolit-poller:latest .

# Install the dependencies with uv in a separate stage, so uv (about 40MB)
# stays out of the final image.
FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /bin/uv

WORKDIR /app/poller

# Use the image's Python instead of downloading one, and install exactly what
# uv.lock pins, without the dev group (pytest). The build fails if uv.lock is
# out of date with pyproject.toml.
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1
COPY poller/pyproject.toml poller/uv.lock ./
RUN uv sync --locked --no-dev

# Same base image and same .venv path as the builder: the virtualenv points at
# the image's Python by absolute path.
FROM python:3.13-slim

WORKDIR /app/poller

COPY --from=builder /app/poller/.venv ./.venv

# Same layout as the repository: poller/message.py finds the schemas at
# ../../common.
COPY common/*.schema.json /app/common/
COPY poller/poller ./poller

# Print logs as they are written.
ENV PYTHONUNBUFFERED=1 \
    PATH="/app/poller/.venv/bin:$PATH"

# Exec form: python is PID 1 and receives SIGTERM from docker stop.
CMD ["python", "-m", "poller"]
