from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from wbops.schema_drift import DOCUMENTED_FIELDS, get_schema_drift
from wbops.staging import stage_wb_export


def _stage(
    path, database, *, items, source="wildberries_statistics_sales", account_scope=None
):
    payload = {
        "source": source,
        "fetched_at": "2026-12-18T10:00:00+00:00",
        "request": {"dateFrom": "2026-12-17T00:00:00", "flag": 0},
        "row_count": len(items),
        "items": items,
    }
    if source == "wildberries_analytics_order_feed":
        payload["request"] = {
            "selectedPeriod": {
                "start": "2026-12-17T00:00:00+03:00",
                "end": "2026-12-18T00:00:00+03:00",
            },
            "pagination": {"offset": 0, "limit": 50},
        }
        payload.update(
            snapshot_time="2026-12-18T07:00:00Z",
            currency="RUB",
        )
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return stage_wb_export(path, database, account_scope=account_scope)


def test_schema_drift_reports_unknown_fields_and_type_variations_without_values(tmp_path):
    export = tmp_path / "sales.json"
    database = tmp_path / "wbops.db"
    _stage(
        export,
        database,
        items=[
            {
                "srid": "private-order-id-one",
                "saleID": "S-001",
                "nmId": 123,
                "date": "2026-12-17",
                "newProviderFlag": True,
            },
            {
                "srid": "private-order-id-two",
                "saleID": "S-002",
                "nmId": "123",
                "date": "2026-12-17",
                "newProviderFlag": False,
            },
        ],
    )

    result = get_schema_drift(database, source="wildberries_statistics_sales")
    report = result["sources"][0]

    assert report["status"] == "review_required"
    assert report["unknown_fields"] == ["newProviderFlag"]
    assert report["type_variations"]["nmId"] == ["number", "string"]
    assert report["fields"]["saleID"]["records_with_field"] == 2
    assert report["fields"]["nmId"]["coverage_percent"] == 100.0
    assert report["sampling_complete"] is True

    rendered = json.dumps(result, ensure_ascii=False)
    assert "private-order-id-one" not in rendered
    assert "private-order-id-two" not in rendered
    assert '"S-001"' not in rendered
    assert '"123"' not in rendered


def test_schema_drift_marks_bounded_sampling_as_incomplete(tmp_path):
    export = tmp_path / "sales.json"
    database = tmp_path / "wbops.db"
    _stage(
        export,
        database,
        items=[
            {"srid": "one", "nmId": 123},
            {"srid": "two", "nmId": 456},
        ],
    )

    report = get_schema_drift(
        database,
        source="wildberries_statistics_sales",
        records_per_page=1,
    )["sources"][0]

    assert report["sampled_records"] == 1
    assert report["records_in_scanned_pages"] == 2
    assert report["sampling_complete"] is False
    assert report["status"] == "sampling_incomplete"


def test_schema_drift_contract_fields_match_machine_readable_mapping():
    contract_path = Path(__file__).parents[1] / "contracts" / "wildberries-normalization-v1.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))

    for source in contract["sources"]:
        expected = set(source["field_rules"]) - {"saleID_prefix"}
        assert DOCUMENTED_FIELDS[source["staging_source"]] == expected


def test_schema_drift_reports_all_provider_sources_without_staged_data(tmp_path):
    result = get_schema_drift(tmp_path / "empty.db")

    assert result["source_filter"] is None
    assert len(result["sources"]) == 5
    assert {row["status"] for row in result["sources"]} == {"no_data"}
    assert all(row["sampling_complete"] is False for row in result["sources"])


@pytest.mark.parametrize(
    "kwargs",
    [
        {"source": "unknown"},
        {"page_limit": 0},
        {"page_limit": True},
        {"records_per_page": 0},
        {"records_per_page": 1.5},
    ],
)
def test_schema_drift_rejects_invalid_filters_and_limits(tmp_path, kwargs):
    with pytest.raises(ValueError):
        get_schema_drift(tmp_path / "empty.db", **kwargs)


def test_schema_drift_cli_emits_only_diagnostic_metadata(tmp_path, monkeypatch, capsys):
    from wbops.cli import main

    export = tmp_path / "sales.json"
    database = tmp_path / "wbops.db"
    _stage(
        export,
        database,
        items=[{"srid": "must-not-be-printed", "nmId": 123, "newField": "secret-value"}],
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "wbops",
            "--db",
            str(database),
            "schema-drift",
            "--source",
            "wildberries_statistics_sales",
        ],
    )
    main()

    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["sources"][0]["unknown_fields"] == ["newField"]
    assert "must-not-be-printed" not in output
    assert "secret-value" not in output



def test_order_feed_schema_drift_reports_documented_fields_without_values(tmp_path):
    export = tmp_path / "order-feed.json"
    database = tmp_path / "wbops.db"
    private_srid = "private-order-feed-srid"
    _stage(
        export,
        database,
        source="wildberries_analytics_order_feed",
        account_scope="seller-main",
        items=[
            {
                "srid": private_srid,
                "nmId": 123,
                "chrtId": 456,
                "createdAt": "2026-12-17T10:00:00+03:00",
                "updatedAt": "2026-12-18T09:00:00+03:00",
                "status": "buyout",
                "cancelType": None,
                "warehouseName": "Warehouse",
                "warehouseRegion": "Region",
                "isMp": False,
                "destinationCity": "City",
                "destinationDistrict": "District",
                "sellerPrice": 1500,
                "isB2b": False,
            }
        ],
    )

    result = get_schema_drift(database, source="wildberries_analytics_order_feed")
    report = result["sources"][0]

    assert report["status"] == "no_unrecognized_fields"
    assert report["unknown_fields"] == []
    assert report["fields"]["status"]["records_with_field"] == 1
    assert report["sampling_complete"] is True
    assert private_srid not in json.dumps(result)
