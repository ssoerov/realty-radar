FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app app

COPY pyproject.toml README.md /app/
COPY src /app/src
COPY config.example.toml /app/config.example.toml
COPY data /app/data

RUN python -m pip install --no-cache-dir "psycopg[binary]==3.2.13"

RUN mkdir -p /app/state && chown -R app:app /app
USER app

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "realty_radar", "healthcheck", "--config", "/app/config.toml"]

CMD ["python", "-m", "realty_radar", "run", "--config", "/app/config.toml"]
