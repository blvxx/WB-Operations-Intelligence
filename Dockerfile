FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WBOPS_DB_PATH=/app/data/wbops.db

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

COPY app.py ./
COPY examples ./examples
RUN mkdir -p /app/data

EXPOSE 8000 8501
