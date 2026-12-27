from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from wbops.demo import build_demo_dataset
from wbops.ingest import load_dataset, read_csv_bundle


def test_sample_csv_bundle_is_importable(tmp_path):
    sample = Path(__file__).parents[1] / "examples" / "sample_csv"
    data, manifest = read_csv_bundle(sample)
    result = load_dataset(data, manifest, tmp_path / "sample.db")
    assert result["loaded"]["products"] == 1
    assert manifest["inventory_movements_complete"] is True


def test_incomplete_movement_manifest_disables_reconciliation(tmp_path):
    from wbops.analytics import get_reconciliation

    data, manifest = build_demo_dataset()
    manifest["inventory_movements_complete"] = False
    db_path = tmp_path / "unverified.db"
    load_dataset(data, manifest, db_path)
    result = get_reconciliation(db_path)
    assert result["status"] == "not_verifiable"
    assert result["rows"] == []
    assert result["reconciliation_passed"] is None
    assert result["reconciliation_passed"] is None


def test_invalid_dataset_does_not_replace_existing_data(tmp_path):
    from wbops.db import get_summary

    db_path = tmp_path / "safe.db"
    data, manifest = build_demo_dataset()
    load_dataset(data, manifest, db_path)
    before = get_summary(db_path)["orders_count"]

    broken, broken_manifest = build_demo_dataset()
    broken["sales"][0]["quantity"] = 0
    with pytest.raises(ValueError, match="greater than zero"):
        load_dataset(broken, broken_manifest, db_path)

    assert get_summary(db_path)["orders_count"] == before


def test_manifest_rejects_string_boolean(tmp_path):
    data, manifest = build_demo_dataset()
    manifest["inventory_movements_complete"] = "false"
    with pytest.raises(ValueError, match="JSON boolean"):
        load_dataset(data, manifest, tmp_path / "manifest.db")


def test_reconciliation_marks_closing_keys_without_opening_snapshot(tmp_path):
    from wbops.analytics import get_reconciliation

    data, manifest = build_demo_dataset()
    data["stock_snapshots"] = [
        row for row in data["stock_snapshots"]
        if not (
            row["sku"] == "WB-1001"
            and row["warehouse"] == "Коледино"
            and row["snapshot_date"] == "2026-11-18"
        )
    ]
    db_path = tmp_path / "missing-opening.db"
    load_dataset(data, manifest, db_path)
    result = get_reconciliation(db_path)
    missing = [
        row for row in result["rows"]
        if row.get("sku") == "WB-1001"
        and row.get("warehouse") == "Коледино"
        and row.get("status") == "not_verifiable"
    ]
    assert len(missing) == 1
    assert missing[0]["reason"] == "Opening snapshot is missing"



@pytest.mark.parametrize("quantity", [1.5, True, float("nan"), float("inf")])
def test_ingestion_rejects_non_integral_or_non_finite_quantities(tmp_path, quantity):
    data, manifest = build_demo_dataset()
    data["sales"][0]["quantity"] = quantity
    with pytest.raises(ValueError, match="integer"):
        load_dataset(data, manifest, tmp_path / "invalid-quantity.db")


@pytest.mark.parametrize("snapshot_value", [0.5, True, -1])
def test_ingestion_rejects_invalid_stock_snapshot_counts(tmp_path, snapshot_value):
    data, manifest = build_demo_dataset()
    data["stock_snapshots"][0]["on_hand"] = snapshot_value
    with pytest.raises(ValueError, match="integer|negative"):
        load_dataset(data, manifest, tmp_path / "invalid-stock.db")


@pytest.mark.parametrize(
    "table,key",
    [
        ("sales", "record_id"),
        ("orders", "order_id"),
        ("inventory_movements", "movement_id"),
    ],
)
def test_ingestion_rejects_duplicate_source_identifiers(tmp_path, table, key):
    data, manifest = build_demo_dataset()
    duplicate = dict(data[table][0])
    data[table].append(duplicate)
    with pytest.raises(ValueError, match="Duplicate"):
        load_dataset(data, manifest, tmp_path / f"duplicate-{table}.db")


def test_ingestion_rejects_malformed_rows_and_manifests(tmp_path):
    data, manifest = build_demo_dataset()
    data["sales"][0] = ["not", "an", "object"]
    with pytest.raises(ValueError, match="expected an object"):
        load_dataset(data, manifest, tmp_path / "malformed-row.db")

    data, _ = build_demo_dataset()
    with pytest.raises(ValueError, match="manifest must be a JSON object"):
        load_dataset(data, [], tmp_path / "malformed-manifest.db")


def test_csv_bundle_rejects_duplicate_headers_and_ragged_rows(tmp_path):
    from wbops.ingest import TABLES

    for table in TABLES:
        (tmp_path / f"{table}.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (tmp_path / "products.csv").write_text("sku,sku\nA,B\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate column names"):
        read_csv_bundle(tmp_path)

    (tmp_path / "products.csv").write_text(
        "sku,name,category\nA,Only two\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="different number of fields"):
        read_csv_bundle(tmp_path)



def test_reconciliation_requires_two_distinct_snapshot_dates(tmp_path):
    from wbops.analytics import get_reconciliation

    data, manifest = build_demo_dataset()
    first_date = min(row["snapshot_date"] for row in data["stock_snapshots"])
    data["stock_snapshots"] = [
        row for row in data["stock_snapshots"] if row["snapshot_date"] == first_date
    ]
    db_path = tmp_path / "one-snapshot.db"
    load_dataset(data, manifest, db_path)

    result = get_reconciliation(db_path)
    assert result["status"] == "not_verifiable"
    assert result["reconciliation_passed"] is None
    assert result["rows"] == []



def test_ingestion_rejects_date_only_value_for_timestamp_fields(tmp_path):
    data, manifest = build_demo_dataset()
    data["sales"][0]["occurred_at"] = "2026-12-17"
    with pytest.raises(ValueError, match="ISO-8601 datetime"):
        load_dataset(data, manifest, tmp_path / "date-only-event.db")


def test_sku_whitespace_is_normalized_for_products_and_all_references(tmp_path):
    from wbops.db import connect

    data, manifest = build_demo_dataset()
    for table in ("products", "sales", "orders", "stock_snapshots", "inventory_movements"):
        for row in data[table]:
            row["sku"] = f"  {row['sku']}  "

    db_path = tmp_path / "normalized-skus.db"
    load_dataset(data, manifest, db_path)

    with connect(db_path) as connection:
        for table in ("products", "sales", "orders", "stock_snapshots", "inventory_movements"):
            values = [row["sku"] for row in connection.execute(f"SELECT DISTINCT sku FROM {table}")]
            assert values
            assert all(value == value.strip() for value in values)


def test_ingestion_rejects_duplicate_skus_after_whitespace_normalization(tmp_path):
    data, manifest = build_demo_dataset()
    duplicate = dict(data["products"][0])
    duplicate["sku"] = f"  {duplicate['sku']}  "
    data["products"].append(duplicate)

    with pytest.raises(ValueError, match="Duplicate product SKU"):
        load_dataset(data, manifest, tmp_path / "duplicate-normalized-sku.db")


@pytest.mark.parametrize("amount", [Decimal("1e10000"), float("inf")])
def test_ingestion_rejects_amounts_outside_finite_float_range(tmp_path, amount):
    data, manifest = build_demo_dataset()
    data["sales"][0]["amount"] = amount

    with pytest.raises(ValueError, match="finite|numeric range"):
        load_dataset(data, manifest, tmp_path / "out-of-range-amount.db")

