from __future__ import annotations

from wbops.analytics import get_daily_sales, get_reconciliation, get_stock_risks, get_summary


def test_summary_contains_consistent_kpis(loaded_db):
    summary = get_summary(loaded_db)
    assert summary["source_kind"] == "synthetic_demo"
    assert summary["sku_count"] == 10
    assert summary["warehouse_count"] == 3
    assert summary["sold_units"] > 0
    assert summary["orders_count"] > 0
    assert summary["net_sales"] == round(
        summary["gross_sales"] - summary["returns_amount"], 2
    )


def test_daily_sales_are_sorted(loaded_db):
    rows = get_daily_sales(loaded_db)
    dates = [row["date"] for row in rows]
    assert dates == sorted(dates)
    assert rows


def test_reconciliation_finds_injected_demo_difference(loaded_db):
    result = get_reconciliation(loaded_db)
    assert result["status"] == "verified"
    assert result["reconciliation_passed"] is False
    differences = [row for row in result["rows"] if row["status"] == "discrepancy"]
    assert len(differences) == 1
    assert differences[0]["sku"] == "WB-1003"
    assert differences[0]["warehouse"] == "Казань"
    assert differences[0]["difference"] == -8


def test_stock_risk_has_expected_fields(loaded_db):
    rows = get_stock_risks(loaded_db)
    assert rows
    assert {"sku", "warehouse", "available", "risk_level"} <= set(rows[0])
