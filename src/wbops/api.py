"""Read-only FastAPI endpoints for local marketplace analytics and source staging."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query

from wbops.analytics import get_daily_sales, get_reconciliation, get_stock_risks
from wbops.collection_audit import audit_collection_integrity
from wbops.db import get_summary, init_db
from wbops.schema_drift import get_schema_drift
from wbops.source_status import get_source_status
from wbops.staging import get_staging_summary


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize local storage before serving API requests."""
    init_db()
    yield


app = FastAPI(
    title="WB Operations Intelligence API",
    version="0.2.0",
    description="Read-only analytics and aggregate source-staging status for a local dataset.",
    lifespan=lifespan,
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "wb-operations-intelligence"}


@app.get("/api/v1/summary")
def summary() -> dict:
    return get_summary()


@app.get("/api/v1/sales/daily")
def daily_sales() -> list[dict]:
    return get_daily_sales()


@app.get("/api/v1/stock-risks")
def stock_risks() -> list[dict]:
    return get_stock_risks()


@app.get("/api/v1/reconciliation")
def reconciliation() -> dict:
    return get_reconciliation()


@app.get("/api/v1/source-staging")
def source_staging() -> dict:
    """Expose counts and freshness only; raw seller payloads remain local."""
    return get_staging_summary()


@app.get("/api/v1/collection-audit")
def collection_audit() -> dict:
    """Audit local collection journals without returning raw seller data."""
    return audit_collection_integrity()


@app.get("/api/v1/source-status")
def source_status() -> dict:
    """Expose canonical origin, raw staging and provider-normalization state."""
    return get_source_status()


@app.get("/api/v1/source-schema")
def source_schema(
    source: str | None = Query(default=None),
    page_limit: int = Query(default=50, ge=1, le=500),
    records_per_page: int = Query(default=5000, ge=1, le=250_000),
) -> dict:
    """Expose sampled provider field names and JSON types, never raw values."""
    try:
        return get_schema_drift(
            source=source,
            page_limit=page_limit,
            records_per_page=records_per_page,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
