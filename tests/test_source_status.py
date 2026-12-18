from __future__ import annotations

import json
from pathlib import Path

from wbops.source_status import get_source_status
from wbops.staging import stage_wb_export


def test_source_status_separates_canonical_data_from_raw_api_staging(loaded_db, tmp_path):
    before = get_source_status(loaded_db)

    assert before["canonical_dataset"]["status"] == "normalized"
    assert before["canonical_dataset"]["origin"] == "synthetic_demo"
    assert before["canonical_dataset"]["row_count"] > 0
    assert before["raw_api_staging"]["status"] == "not_staged"
    assert before["normalization"]["contract_version"] == "1.0.0"
    assert before["normalization"]["contract_state"] == "documented"
    assert before["normalization"]["implementation_state"] == "not_implemented"
    assert before["normalization"]["normalized_provider_rows"] == 0
    assert before["normalization"]["canonical_model_version"] == "2"
    assert before["identity_registry"] == {
        "status": "empty",
        "product_identifier_count": 0,
        "warehouse_identifier_count": 0,
    }

    export = tmp_path / "sales.json"
    payload = {
        "source": "wildberries_statistics_sales",
        "fetched_at": "2026-12-18T10:00:00+00:00",
        "request": {"dateFrom": "2026-12-17T00:00:00", "flag": 0},
        "row_count": 1,
        "items": [{"srid": "private-order-id", "saleID": "S-001"}],
        "note": "Synthetic test fixture",
    }
    export.write_text(json.dumps(payload), encoding="utf-8")
    stage_wb_export(export, loaded_db)

    after = get_source_status(loaded_db)
    assert after["canonical_dataset"] == before["canonical_dataset"]
    assert after["raw_api_staging"]["status"] == "staged_not_normalized"
    assert after["raw_api_staging"]["page_count"] == 1
    assert after["raw_api_staging"]["record_count"] == 1

    source = next(
        item for item in after["raw_api_staging"]["sources"]
        if item["source"] == "wildberries_statistics_sales"
    )
    assert source["status"] == "staged_not_normalized"
    assert source["page_count"] == 1
    assert source["record_count"] == 1
    assert "private-order-id" not in json.dumps(after)


def test_source_status_reports_missing_dataset_and_empty_staging(tmp_path):
    result = get_source_status(tmp_path / "empty.db")

    assert result["canonical_dataset"]["status"] == "missing"
    assert result["canonical_dataset"]["origin"] == "missing"
    assert result["canonical_dataset"]["row_count"] == 0
    assert result["raw_api_staging"]["status"] == "not_staged"
    assert result["raw_api_staging"]["page_count"] == 0
    assert all(
        item["status"] == "not_staged"
        for item in result["raw_api_staging"]["sources"]
    )


def test_machine_readable_normalization_contract_is_versioned_and_gated():
    root = Path(__file__).parents[1]
    contract = json.loads(
        (root / "contracts" / "wildberries-normalization-v1.json").read_text(
            encoding="utf-8"
        )
    )

    assert contract["version"] == "1.0.0"
    assert contract["lifecycle_state"] == "specification_only"
    assert contract["general_rules"]["unknown_fields"].startswith("retain_in_raw_payload")
    assert contract["general_rules"]["stock_metric"].startswith("Do_not_convert")
    assert len(contract["sources"]) == 4
    assert {source["normalization_gate"] for source in contract["sources"]} == {"blocked"}
    assert {
        source["staging_source"] for source in contract["sources"]
    } == {
        "wildberries_statistics_orders",
        "wildberries_statistics_sales",
        "wildberries_analytics_wb_warehouses",
        "wildberries_analytics_seller_warehouses",
    }

def test_source_status_reports_identity_counts_without_exposing_values(loaded_db):
    import json

    from wbops.db import connect
    from wbops.identity import register_product_identifier
    from wbops.source_status import get_source_status

    with connect(loaded_db) as connection:
        sku = connection.execute(
            "SELECT sku FROM products ORDER BY sku LIMIT 1"
        ).fetchone()[0]
    register_product_identifier(
        "barcode", "000-private-fixture", sku,
        account_scope="seller-main", source="fixture", db_path=loaded_db,
    )

    result = get_source_status(loaded_db)
    assert result["identity_registry"] == {
        "status": "configured",
        "product_identifier_count": 1,
        "warehouse_identifier_count": 0,
    }
    assert "000-private-fixture" not in json.dumps(result)
