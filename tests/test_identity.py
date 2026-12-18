from __future__ import annotations

import pytest

from wbops.demo import build_demo_dataset
from wbops.identity import (
    register_product_identifier,
    register_warehouse_identifier,
    resolve_product_identifier,
    resolve_warehouse_identifier,
)
from wbops.ingest import load_dataset


def _skus(db_path):
    from wbops.db import connect

    with connect(db_path) as connection:
        rows = connection.execute("SELECT sku FROM products ORDER BY sku").fetchall()
    return [row["sku"] for row in rows]


def test_product_crosswalk_keeps_namespaces_and_barcode_leading_zeroes(loaded_db):
    sku_a, sku_b = _skus(loaded_db)[:2]
    register_product_identifier(
        "supplier_article", "ABC-001", sku_a,
        account_scope="seller-main", source="fixture",
        observed_at="2026-12-18T10:00:00+03:00", db_path=loaded_db,
    )
    register_product_identifier(
        "nm_id", "1001", sku_b,
        account_scope="seller-main", source="fixture",
        observed_at="2026-12-18T07:00:00Z", db_path=loaded_db,
    )
    register_product_identifier(
        "barcode", "0001234567890", sku_a,
        account_scope="seller-main", source="fixture",
        observed_at="2026-12-18T07:00:00Z", db_path=loaded_db,
    )

    assert resolve_product_identifier(
        "supplier_article", "ABC-001", account_scope="seller-main", db_path=loaded_db
    ) == sku_a
    assert resolve_product_identifier(
        "nm_id", "1001", account_scope="seller-main", db_path=loaded_db
    ) == sku_b
    assert resolve_product_identifier(
        "barcode", "0001234567890", account_scope="seller-main", db_path=loaded_db
    ) == sku_a
    assert resolve_product_identifier(
        "barcode", "0001234567890", account_scope="another-seller", db_path=loaded_db
    ) is None


def test_product_identifier_cannot_be_silently_reassigned(loaded_db):
    sku_a, sku_b = _skus(loaded_db)[:2]
    register_product_identifier(
        "nm_id", 1001, sku_a,
        account_scope="seller-main", source="first-observation", db_path=loaded_db,
    )
    with pytest.raises(ValueError, match="already mapped"):
        register_product_identifier(
            "nm_id", "1001", sku_b,
            account_scope="seller-main", source="conflict", db_path=loaded_db,
        )
    assert resolve_product_identifier(
        "nm_id", "1001", account_scope="seller-main", db_path=loaded_db
    ) == sku_a


def test_product_identifier_history_updates_last_seen_only_forward(loaded_db):
    from wbops.db import connect

    sku = _skus(loaded_db)[0]
    register_product_identifier(
        "chrt_id", "456", sku, account_scope="seller-main", source="first",
        observed_at="2026-12-17T10:00:00Z", db_path=loaded_db,
    )
    register_product_identifier(
        "chrt_id", "456", sku, account_scope="seller-main", source="second",
        observed_at="2026-12-18T10:00:00Z", db_path=loaded_db,
    )
    register_product_identifier(
        "chrt_id", "456", sku, account_scope="seller-main", source="backfill",
        observed_at="2026-12-16T10:00:00Z", db_path=loaded_db,
    )

    with connect(loaded_db) as connection:
        row = connection.execute(
            "SELECT first_seen_at, last_seen_at, first_seen_source, last_seen_source "
            "FROM product_identifiers WHERE identifier_type = 'chrt_id'"
        ).fetchone()
    assert row["first_seen_at"] == "2026-12-17T10:00:00Z"
    assert row["last_seen_at"] == "2026-12-18T10:00:00Z"
    assert row["first_seen_source"] == "first"
    assert row["last_seen_source"] == "second"


def test_product_crosswalk_rejects_unknown_skus_and_invalid_provider_ids(loaded_db):
    sku = _skus(loaded_db)[0]
    with pytest.raises(ValueError, match="Unknown canonical SKU"):
        register_product_identifier(
            "nm_id", 1001, "NOT-IN-DATASET",
            account_scope="seller-main", source="fixture", db_path=loaded_db,
        )
    with pytest.raises(ValueError, match="positive decimal"):
        register_product_identifier(
            "nm_id", "0", sku, account_scope="seller-main",
            source="fixture", db_path=loaded_db,
        )
    with pytest.raises(ValueError, match="leading zeroes"):
        register_product_identifier(
            "barcode", 123456, sku, account_scope="seller-main",
            source="fixture", db_path=loaded_db,
        )
    with pytest.raises(ValueError, match="identifier_type"):
        register_product_identifier(
            "unknown", "x", sku, account_scope="seller-main",
            source="fixture", db_path=loaded_db,
        )
    with pytest.raises(ValueError, match="timezone"):
        register_product_identifier(
            "nm_id", 1001, sku, account_scope="seller-main",
            source="fixture", observed_at="2026-12-18T10:00:00", db_path=loaded_db,
        )


def test_csv_replacement_keeps_retained_sku_mappings_and_prunes_removed_skus(loaded_db):
    from wbops.db import connect

    keep_sku, remove_sku = _skus(loaded_db)[:2]
    register_product_identifier(
        "nm_id", "1001", keep_sku,
        account_scope="seller-main", source="fixture", db_path=loaded_db,
    )
    register_product_identifier(
        "nm_id", "1002", remove_sku,
        account_scope="seller-main", source="fixture", db_path=loaded_db,
    )

    data, manifest = build_demo_dataset()
    reduced = {
        "products": [row for row in data["products"] if row["sku"] == keep_sku],
        "sales": [],
        "orders": [],
        "stock_snapshots": [],
        "inventory_movements": [],
    }
    load_dataset(reduced, manifest, loaded_db)

    assert resolve_product_identifier(
        "nm_id", "1001", account_scope="seller-main", db_path=loaded_db
    ) == keep_sku
    assert resolve_product_identifier(
        "nm_id", "1002", account_scope="seller-main", db_path=loaded_db
    ) is None
    with connect(loaded_db) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_warehouse_crosswalk_uses_stable_id_and_blocks_reassignment(loaded_db):
    register_warehouse_identifier(
        "wb", "77", "Коледино",
        account_scope="seller-main", source="first", display_name="Коледино",
        observed_at="2026-12-17T10:00:00Z", db_path=loaded_db,
    )
    register_warehouse_identifier(
        "wb", 77, "Коледино",
        account_scope="seller-main", source="second",
        display_name="Коледино (обновлено)",
        observed_at="2026-12-18T10:00:00Z", db_path=loaded_db,
    )
    assert resolve_warehouse_identifier(
        "wb", "77", account_scope="seller-main", db_path=loaded_db
    ) == "Коледино"
    assert resolve_warehouse_identifier(
        "seller", "77", account_scope="seller-main", db_path=loaded_db
    ) is None
    with pytest.raises(ValueError, match="already mapped"):
        register_warehouse_identifier(
            "wb", "77", "Другой склад",
            account_scope="seller-main", source="conflict", db_path=loaded_db,
        )
    with pytest.raises(ValueError, match="warehouse_type"):
        register_warehouse_identifier(
            "unknown", "77", "Коледино",
            account_scope="seller-main", source="fixture", db_path=loaded_db,
        )


def test_warehouse_ids_are_isolated_by_account_scope(loaded_db):
    register_warehouse_identifier(
        "wb", "77", "Склад первого продавца",
        account_scope="seller-one", source="fixture", db_path=loaded_db,
    )
    register_warehouse_identifier(
        "wb", "77", "Склад второго продавца",
        account_scope="seller-two", source="fixture", db_path=loaded_db,
    )
    assert resolve_warehouse_identifier(
        "wb", "77", account_scope="seller-one", db_path=loaded_db
    ) == "Склад первого продавца"
    assert resolve_warehouse_identifier(
        "wb", "77", account_scope="seller-two", db_path=loaded_db
    ) == "Склад второго продавца"
