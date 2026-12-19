from __future__ import annotations

import json

import pytest

from wbops.db import connect
from wbops.staging import stage_wb_export


def order_item(**overrides):
    item = {
        "srid": "order-001",
        "nmId": 123456,
        "chrtId": 654321,
        "createdAt": "2026-12-17T10:00:00+03:00",
        "updatedAt": "2026-12-18T09:00:00+03:00",
        "status": "buyout",
        "cancelType": None,
        "warehouseName": "Коледино",
        "warehouseRegion": "Московская область",
        "isMp": False,
        "destinationCity": "Москва",
        "destinationDistrict": "Центральный",
        "sellerPrice": 1500,
        "isB2b": False,
        "futureProviderField": {"preserved": True},
    }
    item.update(overrides)
    return item


def export_payload(items=None, **overrides):
    payload = {
        "source": "wildberries_analytics_order_feed",
        "fetched_at": "2026-12-18T08:00:00+00:00",
        "request": {
            "selectedPeriod": {
                "start": "2026-12-17T00:00:00+03:00",
                "end": "2026-12-18T00:00:00+03:00",
            },
            "pagination": {"offset": 0, "limit": 50},
        },
        "row_count": 1 if items is None else len(items),
        "snapshot_time": "2026-12-18T07:00:00Z",
        "currency": "RUB",
        "items": [order_item()] if items is None else items,
    }
    payload.update(overrides)
    return payload


def write_export(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_order_feed_landing_persists_typed_fields_and_source_provenance(tmp_path):
    source = tmp_path / "order-feed.json"
    database = tmp_path / "wbops.db"
    payload = export_payload()
    write_export(source, payload)

    result = stage_wb_export(source, database, account_scope="seller-main")

    landing = result["order_feed_landing"]
    assert landing["status"] == "staged"
    assert landing["account_scope"] == "seller-main"
    assert landing["row_count"] == 1
    assert landing["validated_count"] == 1
    assert landing["quarantined_count"] == 0
    assert landing["normalizer_version"] == "1.0.0"

    with connect(database) as connection:
        snapshot = connection.execute(
            "SELECT * FROM wb_order_feed_snapshots"
        ).fetchone()
        row = connection.execute("SELECT * FROM wb_order_feed_items").fetchone()

    assert snapshot["snapshot_time"] == "2026-12-18T07:00:00Z"
    assert snapshot["currency"] == "RUB"
    assert snapshot["period_start"] == "2026-12-17T00:00:00+03:00"
    assert snapshot["page_offset"] == 0
    assert snapshot["row_count"] == 1
    assert row["srid"] == "order-001"
    assert row["nm_id"] == "123456"
    assert row["chrt_id"] == "654321"
    assert row["provider_status"] == "buyout"
    assert row["is_mp"] == 0
    assert row["is_b2b"] == 0
    assert row["seller_price_json"] == "1500"
    assert json.loads(row["raw_item_json"])["futureProviderField"] == {"preserved": True}


def test_order_feed_unknown_status_and_invalid_fields_are_quarantined_not_coerced(tmp_path):
    source = tmp_path / "order-feed.json"
    database = tmp_path / "wbops.db"
    item = order_item(status="inTransit", createdAt="2026-12-17T10:00:00")
    write_export(source, export_payload(items=[item]))

    result = stage_wb_export(source, database, account_scope="seller-main")

    assert result["order_feed_landing"]["validated_count"] == 0
    assert result["order_feed_landing"]["quarantined_count"] == 1
    with connect(database) as connection:
        row = connection.execute("SELECT * FROM wb_order_feed_items").fetchone()

    errors = json.loads(row["validation_errors_json"])
    assert row["validation_state"] == "quarantined"
    assert row["provider_status"] == "inTransit"
    assert "status:unknown_enum" in errors
    assert "createdAt:missing_or_invalid" in errors
    assert json.loads(row["raw_item_json"])["status"] == "inTransit"


def test_order_feed_page_is_idempotent_per_account_scope(tmp_path):
    source = tmp_path / "order-feed.json"
    database = tmp_path / "wbops.db"
    write_export(source, export_payload())

    first = stage_wb_export(source, database, account_scope="seller-main")
    repeated = stage_wb_export(source, database, account_scope="seller-main")
    second_scope = stage_wb_export(source, database, account_scope="seller-second")

    assert first["order_feed_landing"]["status"] == "staged"
    assert repeated["order_feed_landing"]["status"] == "already_staged"
    assert second_scope["order_feed_landing"]["status"] == "staged"

    with connect(database) as connection:
        raw_count = connection.execute(
            "SELECT COUNT(*) FROM api_staging_pages"
        ).fetchone()[0]
        page_count = connection.execute(
            "SELECT COUNT(*) FROM wb_order_feed_snapshots"
        ).fetchone()[0]
        row_count = connection.execute(
            "SELECT COUNT(*) FROM wb_order_feed_items"
        ).fetchone()[0]
        scopes = {
            row["account_scope"]
            for row in connection.execute(
                "SELECT account_scope FROM wb_order_feed_snapshots"
            ).fetchall()
        }

    assert raw_count == 1
    assert page_count == 2
    assert row_count == 2
    assert scopes == {"seller-main", "seller-second"}


def test_order_feed_landing_requires_non_secret_account_scope_before_writing(tmp_path):
    source = tmp_path / "order-feed.json"
    database = tmp_path / "wbops.db"
    write_export(source, export_payload())

    with pytest.raises(ValueError, match="requires --account-scope"):
        stage_wb_export(source, database)

    with pytest.raises(ValueError, match="non-secret alias"):
        stage_wb_export(source, database, account_scope="bad scope")

    assert not database.exists()


def test_order_feed_landing_never_mutates_canonical_business_tables(loaded_db, tmp_path):
    source = tmp_path / "order-feed.json"
    write_export(source, export_payload())
    canonical_tables = (
        "products",
        "sales",
        "orders",
        "stock_snapshots",
        "inventory_movements",
        "dataset_meta",
    )

    with connect(loaded_db) as connection:
        before = {
            table: [
                tuple(row)
                for row in connection.execute(
                    f"SELECT * FROM {table} ORDER BY rowid"
                ).fetchall()
            ]
            for table in canonical_tables
        }

    result = stage_wb_export(source, loaded_db, account_scope="seller-main")

    with connect(loaded_db) as connection:
        after = {
            table: [
                tuple(row)
                for row in connection.execute(
                    f"SELECT * FROM {table} ORDER BY rowid"
                ).fetchall()
            ]
            for table in canonical_tables
        }

    assert result["order_feed_landing"]["validated_count"] == 1
    assert after == before
