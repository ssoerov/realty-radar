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

RUN mkdir -p /app/state && chown -R app:app /app
USER app

CMD ["python", "-m", "realty_radar", "run", "--config", "/app/config.toml"]

