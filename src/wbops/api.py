"""Read-only FastAPI endpoints for the local analytics dataset."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from wbops.analytics import get_daily_sales, get_reconciliation, get_stock_risks
from wbops.db import get_summary, init_db


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize local storage before serving API requests."""
    init_db()
    yield


app = FastAPI(
    title="WB Operations Intelligence API",
    version="0.1.0",
    description="Read-only analytics over a local demo or imported CSV dataset.",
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
