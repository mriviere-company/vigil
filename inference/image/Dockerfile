# syntax=docker/dockerfile:1
#
# Build context is `inference/`, NOT `inference/image/` — image/pyproject.toml
# depends on vigil-common via a path source (`../common`, editable), so
# the build needs both `image/` and `common/` inside the same context to
# resolve it. compose/CI must build this with `context: inference/`,
# `dockerfile: image/Dockerfile` (the text service's Dockerfile mirrors this
# with `dockerfile: text/Dockerfile`).
#
# Multi-stage build. Stages:
#   model         throwaway: downloads the pinned ONNX model from the Hub
#   builder       runtime venv (onnxruntime + pillow, no Hub client)
#   runtime-stub  app only, MODEL_BACKEND=stub: tiny and instant, for fast
#                 dev/CI where deterministic fake scores are enough
#   runtime       DEFAULT target (last stage): runtime-stub + the baked-in model,
#                 MODEL_BACKEND=onnx. `docker run` gives real verdicts with
#                 zero extra steps (no volume, no download at start-up).
# Image size is measured and must stay < 800 MB (CLAUDE.md "Containers"
# standard). The int8 ViT model adds ~90 MB.
#
# The model stage is independent of app code, so editing app/ never
# re-downloads the model; it only re-runs if pyproject.toml, uv.lock or
# scripts/fetch_model.py (which pins the Hub revision) change.

# Python 3.12 everywhere (the project standard): onnxruntime publishes no
# wheel for 3.15 yet, so the newest python:*-slim cannot run the service.
FROM python:3.12-slim AS model

COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /uvx /usr/local/bin/

WORKDIR /build
COPY image/pyproject.toml image/uv.lock ./
# --only-group fetch: just huggingface-hub, not the project or vigil-common.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --only-group fetch
COPY image/scripts/fetch_model.py ./scripts/fetch_model.py
# Writes /build/models/onnx/model_quantized.onnx at the pinned revision.
RUN .venv/bin/python scripts/fetch_model.py

FROM python:3.12-slim AS builder

# Pin uv's own image (matches the version used in local dev) rather than
# `:latest`, for reproducible builds.
COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /uvx /usr/local/bin/

# The venv must be built at the SAME absolute path it occupies in the
# runtime stage: console scripts (uvicorn, ...) hard-code the venv path in
# their shebang at install time, so a venv built in /build and copied to
# /app fails at exec with a misleading "no such file or directory".
WORKDIR /app

# vigil-common first: it's the path dependency, copied to the same
# absolute location (`/common`) that `uv sync` below will record in the
# editable install — the runtime stage re-copies it to that same path.
COPY common /common

# Copy manifests before app code so dependency layers cache independently of
# app code changes.
COPY image/pyproject.toml image/uv.lock ./
# --frozen: install exactly what's in uv.lock, no re-resolution.
# --no-dev: skip pytest/ruff/mypy — dev-only tooling has no place at runtime.
# --no-install-project: there's no project package to install, only its deps
# (vigil-common is a *dependency*, not this project, so it's still
# installed by this step).
RUN uv sync --frozen --no-dev --no-install-project

COPY image/app ./app

FROM python:3.12-slim AS runtime-stub

# Never run the service as root.
RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --shell /usr/sbin/nologin app

WORKDIR /app

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --from=builder --chown=app:app /app/app /app/app
# vigil-common is installed *editable* (per-service lock/venv, not a uv
# workspace — see image/pyproject.toml) so the venv only points at this path
# rather than embedding a copy; it must exist at the same absolute path here
# too, or imports fail at runtime.
COPY --from=builder --chown=app:app /common /common

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    MODEL_BACKEND=stub

USER app

EXPOSE 8002

# curl isn't present in python:3.12-slim; use the stdlib instead.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8002/health', timeout=2)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8002"]

# Default target: the stub image plus real weights. Own stage so
# `--target runtime-stub` stays model-free. Files are root-owned and
# world-readable (read-only for the non-root `app` user, which is all it
# needs); the path is absolute so it does not depend on the working directory.
FROM runtime-stub AS runtime

COPY --from=model /build/models/onnx/model_quantized.onnx /app/models/onnx/model_quantized.onnx

ENV MODEL_BACKEND=onnx \
    MODEL_PATH=/app/models/onnx/model_quantized.onnx

# Apache-2.0 section 4 / MIT: redistributing the weights means shipping their
# licences and notices. World-readable, root-owned.
COPY THIRD_PARTY_NOTICES.md /app/THIRD_PARTY_NOTICES.md
COPY licenses/ /app/licenses/
