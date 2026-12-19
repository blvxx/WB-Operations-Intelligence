from __future__ import annotations

import json

import pytest

from wbops.db import connect
from wbops.source_landing import TYPED_SOURCE_LANDING_SOURCES
from wbops.staging import get_staging_summary, stage_wb_export


def statistics_item(source: str, **overrides):
    item = {
        "srid": "order-001",
        "date": "2026-12-17T10:00:00",
        "lastChangeDate": "2026-12-18T09:00:00",
        "nmId": 123456,
        "supplierArticle": "SKU-001",
        "barcode": "0001234567890",
        "warehouseName": "Коледино",
        "warehouseType": "Склад WB",
        "regionName": "Московская",
        "isCancel": False,
        "isSupply": False,
        "isRealization": True,
        "totalPrice": 1500,
        "discountPercent": 10,
        "spp": 5,
        "finishedPrice": 1200,
        "priceWithDisc": 1350,
        "forPay": 1100,
    }
    if source == "wildberries_statistics_sales":
        item["saleID"] = "S-001"
    item.update(overrides)
    return item


def stock_item(source: str, **overrides):
    item = {
        "nmId": 123456,
        "chrtId": 654321,
        "warehouseId": -999999 if source == "wildberries_analytics_wb_warehouses" else 77,
        "warehouseName": "Склад WB РФ" if source == "wildberries_analytics_wb_warehouses" else "Мой склад",
        "regionName": "Россия" if source == "wildberries_analytics_wb_warehouses" else "Московская",
        "quantity": 43,
    }
    if source == "wildberries_analytics_wb_warehouses":
        item.update(inWayToClient=14, inWayFromClient=11)
    item.update(overrides)
    return item


def export_payload(source, items, request=None):
    if request is None:
        request = (
            {"dateFrom": "2026-12-17T00:00:00", "flag": 0}
            if source in {"wildberries_statistics_orders", "wildberries_statistics_sales"}
            else {"nmIds": [], "chrtIds": [], "offset": 0, "limit": 250000}
        )
    return {
        "source": source,
        "fetched_at": "2026-12-18T08:00:00+00:00",
        "request": request,
        "row_count": len(items),
        "items": items,
    }


def write_export(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("source", sorted(TYPED_SOURCE_LANDING_SOURCES))
def test_typed_landing_preserves_valid_source_rows_and_raw_payload(tmp_path, source):
    export = tmp_path / "source.json"
    database = tmp_path / "wbops.db"
    item = (
        statistics_item(source)
        if source in {"wildberries_statistics_orders", "wildberries_statistics_sales"}
        else stock_item(source)
    )
    write_export(export, export_payload(source, [item]))

    result = stage_wb_export(export, database, account_scope="seller-main")

    landing = result["typed_source_landing"]
    assert landing["status"] == "staged"
    assert landing["source"] == source
    assert landing["account_scope"] == "seller-main"
    assert landing["row_count"] == 1
    assert landing["validated_count"] == 1
    assert landing["quarantined_count"] == 0

    with connect(database) as connection:
        page = connection.execute(
            "SELECT * FROM wb_source_landing_pages"
        ).fetchone()
        row = connection.execute(
            "SELECT * FROM wb_source_landing_rows"
        ).fetchone()

    assert page["source"] == source
    assert page["row_count"] == 1
    assert row["validation_state"] == "validated"
    assert json.loads(row["raw_item_json"]) == item

    if source in {"wildberries_statistics_orders", "wildberries_statistics_sales"}:
        assert row["srid"] == "order-001"
        assert row["nm_id"] == "123456"
        assert row["provider_date"] == "2026-12-17T10:00:00"
        assert row["last_change_date"] == "2026-12-18T09:00:00"
        assert row["barcode"] == "0001234567890"
        money = json.loads(row["money_fields_json"])
        assert money["forPay"] == 1100
        assert money["priceWithDisc"] == 1350
        if source == "wildberries_statistics_sales":
            assert row["sale_id"] == "S-001"
    else:
        assert row["nm_id"] == "123456"
        assert row["chrt_id"] == "654321"
        assert row["warehouse_id"] == (
            "-999999" if source == "wildberries_analytics_wb_warehouses" else "77"
        )
        assert row["quantity_available"] == 43
        assert row["is_cancel"] is None
        if source == "wildberries_analytics_wb_warehouses":
            assert row["in_way_to_client"] == 14
            assert row["in_way_from_client"] == 11
        else:
            assert row["in_way_to_client"] is None


def test_statistics_rows_quarantine_missing_ids_invalid_timestamps_and_bad_types(tmp_path):
    export = tmp_path / "orders.json"
    database = tmp_path / "wbops.db"
    valid = statistics_item("wildberries_statistics_orders")
    invalid = statistics_item(
        "wildberries_statistics_orders",
        srid=" ",
        nmId=True,
        date="not-a-date",
        isCancel="false",
        totalPrice="1500",
    )
    write_export(
        export,
        export_payload("wildberries_statistics_orders", [valid, invalid]),
    )

    result = stage_wb_export(export, database, account_scope="seller-main")

    assert result["typed_source_landing"]["validated_count"] == 1
    assert result["typed_source_landing"]["quarantined_count"] == 1
    with connect(database) as connection:
        rows = connection.execute(
            "SELECT * FROM wb_source_landing_rows ORDER BY row_index"
        ).fetchall()
    errors = json.loads(rows[1]["validation_errors_json"])
    assert rows[1]["validation_state"] == "quarantined"
    assert "srid:missing_or_invalid" in errors
    assert "nmId:missing_or_invalid" in errors
    assert "date:missing_or_invalid" in errors
    assert "isCancel:expected_boolean" in errors
    assert "totalPrice:expected_finite_number" in errors


def test_stock_rows_quarantine_negative_fractional_and_boolean_quantities(tmp_path):
    export = tmp_path / "stock.json"
    database = tmp_path / "wbops.db"
    valid = stock_item("wildberries_analytics_wb_warehouses")
    invalid = stock_item(
        "wildberries_analytics_wb_warehouses",
        quantity=-1,
        inWayToClient=1.5,
    )
    boolean = stock_item(
        "wildberries_analytics_wb_warehouses",
        quantity=True,
    )
    write_export(
        export,
        export_payload("wildberries_analytics_wb_warehouses", [valid, invalid, boolean]),
    )

    result = stage_wb_export(export, database, account_scope="seller-main")

    assert result["typed_source_landing"]["validated_count"] == 1
    assert result["typed_source_landing"]["quarantined_count"] == 2
    with connect(database) as connection:
        rows = connection.execute(
            "SELECT * FROM wb_source_landing_rows ORDER BY row_index"
        ).fetchall()
    assert rows[0]["quantity_available"] == 43
    assert rows[1]["quantity_available"] is None
    assert rows[2]["quantity_available"] is None
    assert "quantity:expected_non_negative_integer" in json.loads(
        rows[1]["validation_errors_json"]
    )


def test_typed_landing_is_idempotent_per_page_and_account_scope(tmp_path):
    export = tmp_path / "orders.json"
    database = tmp_path / "wbops.db"
    write_export(
        export,
        export_payload(
            "wildberries_statistics_orders",
            [statistics_item("wildberries_statistics_orders")],
        ),
    )

    first = stage_wb_export(export, database, account_scope="seller-main")
    repeated = stage_wb_export(export, database, account_scope="seller-main")
    second_scope = stage_wb_export(export, database, account_scope="seller-secondary")

    assert first["typed_source_landing"]["status"] == "staged"
    assert repeated["typed_source_landing"]["status"] == "already_staged"
    assert second_scope["typed_source_landing"]["status"] == "staged"
    with connect(database) as connection:
        page_count = connection.execute(
            "SELECT COUNT(*) FROM wb_source_landing_pages"
        ).fetchone()[0]
        row_count = connection.execute(
            "SELECT COUNT(*) FROM wb_source_landing_rows"
        ).fetchone()[0]
    assert page_count == 2
    assert row_count == 2


def test_source_landing_is_opt_in_for_legacy_raw_statistics_and_stock_exports(tmp_path):
    export = tmp_path / "orders.json"
    database = tmp_path / "wbops.db"
    write_export(
        export,
        export_payload(
            "wildberries_statistics_orders",
            [statistics_item("wildberries_statistics_orders")],
        ),
    )

    result = stage_wb_export(export, database)

    assert result["status"] == "staged"
    assert "typed_source_landing" not in result
    with connect(database) as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert "wb_source_landing_pages" not in tables


def test_source_landing_requires_non_secret_account_scope_before_writing(tmp_path):
    export = tmp_path / "stock.json"
    database = tmp_path / "wbops.db"
    write_export(
        export,
        export_payload(
            "wildberries_analytics_seller_warehouses",
            [stock_item("wildberries_analytics_seller_warehouses")],
        ),
    )

    with pytest.raises(ValueError, match="requires --account-scope"):
        stage_wb_export(export, database, account_scope="bad scope")

    assert not database.exists()


def test_source_landing_does_not_mutate_canonical_business_dataset(loaded_db, tmp_path):
    from wbops.db import get_summary

    export = tmp_path / "sales.json"
    source = "wildberries_statistics_sales"
    write_export(export, export_payload(source, [statistics_item(source)]))

    with connect(loaded_db) as connection:
        before = {
            table: [
                tuple(row)
                for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            ]
            for table in (
                "products", "sales", "orders", "stock_snapshots",
                "inventory_movements", "dataset_meta",
            )
        }
    before_summary = get_summary(loaded_db)

    result = stage_wb_export(export, loaded_db, account_scope="seller-main")

    with connect(loaded_db) as connection:
        after = {
            table: [
                tuple(row)
                for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            ]
            for table in (
                "products", "sales", "orders", "stock_snapshots",
                "inventory_movements", "dataset_meta",
            )
        }

    assert result["typed_source_landing"]["validated_count"] == 1
    assert after == before
    assert get_summary(loaded_db) == before_summary


def test_staging_summary_exposes_typed_counts_without_source_identifiers(tmp_path):
    export = tmp_path / "sales.json"
    database = tmp_path / "wbops.db"
    source = "wildberries_statistics_sales"
    item = statistics_item(source, srid="private-srid", saleID="S-private")
    write_export(export, export_payload(source, [item]))
    stage_wb_export(export, database, account_scope="seller-main")

    summary = get_staging_summary(database)
    typed = summary["typed_source_landings"][source]
    assert typed == {
        "status": "typed_source_landing",
        "page_count": 1,
        "record_count": 1,
        "validated_count": 1,
        "quarantined_count": 0,
        "last_fetched_at": "2026-12-18T08:00:00+00:00",
    }
    rendered = json.dumps(summary)
    assert "private-srid" not in rendered
    assert "S-private" not in rendered



def test_source_status_exposes_typed_landings_and_quarantine_without_identifiers(tmp_path):
    from wbops.source_status import get_source_status

    database = tmp_path / "wbops.db"
    exports = [
        (
            "wildberries_statistics_sales",
            [statistics_item("wildberries_statistics_sales", srid="secret-srid")],
        ),
        (
            "wildberries_analytics_wb_warehouses",
            [stock_item("wildberries_analytics_wb_warehouses")],
        ),
    ]
    for index, (source, items) in enumerate(exports):
        export = tmp_path / f"source-{index}.json"
        write_export(export, export_payload(source, items))
        stage_wb_export(export, database, account_scope="seller-main")

    result = get_source_status(database)
    landings = result["raw_api_staging"]["typed_source_landings"]
    stats = next(
        item for item in result["raw_api_staging"]["sources"]
        if item["source"] == "wildberries_statistics_sales"
    )
    stocks = next(
        item for item in result["raw_api_staging"]["sources"]
        if item["source"] == "wildberries_analytics_wb_warehouses"
    )

    assert landings["wildberries_statistics_sales"]["validated_count"] == 1
    assert landings["wildberries_analytics_wb_warehouses"]["validated_count"] == 1
    assert stats["status"] == "typed_source_landing"
    assert stats["landing_page_count"] == 1
    assert stocks["status"] == "typed_source_landing"
    assert stocks["landing_record_count"] == 1
    assert result["normalization"]["implementation_state"] == "not_implemented"
    assert result["normalization"]["source_landing_state"] == "partial"
    assert set(result["normalization"]["source_landing_sources"]) == {
        "wildberries_statistics_sales",
        "wildberries_analytics_wb_warehouses",
    }
    assert "secret-srid" not in json.dumps(result)
