"""Public analytics facade used by the API, CLI and dashboard."""

from wbops.db import get_daily_sales, get_reconciliation, get_stock_risks, get_summary

__all__ = ["get_daily_sales", "get_reconciliation", "get_stock_risks", "get_summary"]
