FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --shell /bin/bash appuser

COPY backend/pyproject.toml /app/pyproject.toml
COPY backend/alembic.ini /app/alembic.ini
COPY backend/app /app/app
COPY backend/fixtures /app/fixtures

RUN pip install --no-cache-dir . && \
    mkdir -p /data && \
    chown -R appuser:appuser /app /data

USER appuser
