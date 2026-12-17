from __future__ import annotations

import json

import pytest

from wbops.db import connect
from wbops.staging import get_staging_summary, stage_wb_export


def export_payload(**overrides):
    payload = {
        "source": "wildberries_statistics_sales",
        "fetched_at": "2026-12-17T10:00:00+00:00",
        "request": {"dateFrom": "2026-12-01T00:00:00", "flag": 0},
        "row_count": 1,
        "items": [{"srid": "demo-1", "nmId": 123, "warehouseName": "Demo"}],
        "note": "Preliminary operational data",
    }
    payload.update(overrides)
    return payload


def write_export(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_stage_wb_export_is_idempotent_and_preserves_raw_payload(tmp_path):
    source = tmp_path / "sales.json"
    database = tmp_path / "wbops.db"
    payload = export_payload()
    write_export(source, payload)

    first = stage_wb_export(source, database)
    second = stage_wb_export(source, database)

    assert first["status"] == "staged"
    assert second["status"] == "already_staged"
    assert first["page_sha256"] == second["page_sha256"]
    assert first["row_count"] == 1

    with connect(database) as connection:
        rows = connection.execute("SELECT * FROM api_staging_pages").fetchall()
    assert len(rows) == 1
    assert json.loads(rows[0]["payload_json"]) == payload


def test_staging_summary_exposes_counts_not_raw_records(tmp_path):
    source = tmp_path / "orders.json"
    database = tmp_path / "wbops.db"
    write_export(
        source,
        export_payload(
            source="wildberries_statistics_orders",
            items=[{"srid": "one"}, {"srid": "two"}],
            row_count=2,
        ),
    )
    stage_wb_export(source, database)

    summary = get_staging_summary(database)
    assert summary["page_count"] == 1
    assert summary["record_count"] == 2
    assert summary["by_source"][0]["source"] == "wildberries_statistics_orders"
    assert "items" not in summary


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"source": "unknown"}, "Unsupported Wildberries source"),
        ({"row_count": 99}, "row_count must equal"),
        ({"fetched_at": "2026-12-17T10:00:00"}, "must include a timezone"),
        ({"request": []}, "request must be a JSON object"),
        ({"items": ["not-an-object"]}, "items must be an array"),
    ],
)
def test_stage_wb_export_rejects_invalid_metadata(tmp_path, overrides, message):
    source = tmp_path / "invalid.json"
    write_export(source, export_payload(**overrides))
    with pytest.raises(ValueError, match=message):
        stage_wb_export(source, tmp_path / "wbops.db")


def test_stage_wb_export_never_persists_authentication_fields(tmp_path):
    source = tmp_path / "secret.json"
    write_export(source, export_payload(items=[{"srid": "one", "Authorization": "secret"}]))
    with pytest.raises(ValueError, match="sensitive field"):
        stage_wb_export(source, tmp_path / "wbops.db")


def test_stage_wb_export_rejects_non_json_input(tmp_path):
    source = tmp_path / "broken.json"
    source.write_text("{bad json", encoding="utf-8")
    with pytest.raises(ValueError, match="valid UTF-8 JSON"):
        stage_wb_export(source, tmp_path / "wbops.db")
