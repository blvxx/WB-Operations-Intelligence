from __future__ import annotations

import json
import sqlite3

import pytest

from wbops.db import connect, init_db
from wbops.staging import get_staging_summary, list_staged_pages, stage_wb_export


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



def test_staging_deduplicates_same_api_page_across_fetch_timestamps(tmp_path):
    source = tmp_path / "page.json"
    database = tmp_path / "wbops.db"
    first_payload = export_payload()
    write_export(source, first_payload)
    first = stage_wb_export(source, database)

    later_payload = {
        **first_payload,
        "fetched_at": "2026-12-17T11:00:00+00:00",
        "note": "The same provider page was fetched again later",
    }
    write_export(source, later_payload)
    second = stage_wb_export(source, database)

    assert first["page_sha256"] == second["page_sha256"]
    assert second["status"] == "already_staged"
    with connect(database) as connection:
        count = connection.execute("SELECT COUNT(*) AS total FROM api_staging_pages").fetchone()
        stored = connection.execute("SELECT payload_json FROM api_staging_pages").fetchone()
    assert count["total"] == 1
    assert json.loads(stored["payload_json"])["fetched_at"] == first_payload["fetched_at"]


def test_staging_identity_changes_when_request_or_items_change(tmp_path):
    source = tmp_path / "page.json"
    database = tmp_path / "wbops.db"
    base = export_payload()
    write_export(source, base)
    first = stage_wb_export(source, database)

    changed_request = {**base, "request": {"dateFrom": "2026-12-02T00:00:00", "flag": 0}}
    write_export(source, changed_request)
    second = stage_wb_export(source, database)

    changed_items = {
        **base,
        "items": [{"srid": "different", "nmId": 123, "warehouseName": "Demo"}],
    }
    write_export(source, changed_items)
    third = stage_wb_export(source, database)

    assert len({first["page_sha256"], second["page_sha256"], third["page_sha256"]}) == 3
    assert get_staging_summary(database)["page_count"] == 3


def test_order_feed_snapshot_and_currency_are_part_of_staging_identity(tmp_path):
    source = tmp_path / "order-feed.json"
    database = tmp_path / "wbops.db"
    base = export_payload(
        source="wildberries_analytics_order_feed",
        request={
            "selectedPeriod": {
                "start": "2026-12-17T00:00:00+03:00",
                "end": "2026-12-18T00:00:00+03:00",
            },
            "pagination": {"offset": 0, "limit": 50},
        },
        items=[{"srid": "same-order", "status": "created"}],
        row_count=1,
        currency="RUB",
        snapshot_time="2026-12-18T07:00:00Z",
    )
    write_export(source, base)
    first = stage_wb_export(source, database, account_scope="seller-main")

    # Fetch time and display notes must not split an otherwise identical snapshot page.
    write_export(
        source,
        {**base, "fetched_at": "2026-12-18T08:10:00+00:00", "note": "Fetched again"},
    )
    same_page = stage_wb_export(source, database, account_scope="seller-main")

    # The first page has no snapshot token in its request, so response snapshotTime
    # must participate in the identity even when the item records are unchanged.
    write_export(
        source,
        {**base, "snapshot_time": "2026-12-18T08:00:00Z"},
    )
    new_snapshot = stage_wb_export(source, database, account_scope="seller-main")

    write_export(
        source,
        {**base, "currency": "USD"},
    )
    new_currency = stage_wb_export(source, database, account_scope="seller-main")

    assert first["status"] == "staged"
    assert same_page["status"] == "already_staged"
    assert first["page_sha256"] == same_page["page_sha256"]
    assert new_snapshot["status"] == "staged"
    assert new_currency["status"] == "staged"
    assert len({
        first["page_sha256"],
        new_snapshot["page_sha256"],
        new_currency["page_sha256"],
    }) == 3
    assert get_staging_summary(database)["page_count"] == 3


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"snapshot_time": None}, "missing snapshot_time"),
        ({"snapshot_time": "not-a-date"}, "ISO-8601 datetime"),
        ({"snapshot_time": "2026-12-18T07:00:00"}, "must include a timezone"),
        ({"currency": "  "}, "currency must be a non-empty string"),
    ],
)
def test_order_feed_staging_requires_snapshot_provenance(tmp_path, overrides, message):
    source = tmp_path / "order-feed.json"
    payload = export_payload(
        source="wildberries_analytics_order_feed",
        request={
            "selectedPeriod": {
                "start": "2026-12-17T00:00:00+03:00",
                "end": "2026-12-18T00:00:00+03:00",
            },
            "pagination": {"offset": 0, "limit": 50},
        },
        items=[{"srid": "same-order", "status": "created"}],
        row_count=1,
        currency="RUB",
        snapshot_time="2026-12-18T07:00:00Z",
    )
    payload.update(overrides)
    write_export(source, payload)

    with pytest.raises(ValueError, match=message):
        stage_wb_export(source, tmp_path / "wbops.db", account_scope="seller-main")


@pytest.mark.parametrize(
    "key",
    ["accessToken", "api-key", "x-api-key", "refresh_token", "clientSecret", "set-cookie"],
)
def test_stage_wb_export_rejects_common_credential_aliases(tmp_path, key):
    source = tmp_path / "secret.json"
    write_export(source, export_payload(items=[{"srid": "one", key: "secret-value"}]))
    with pytest.raises(ValueError, match="sensitive field"):
        stage_wb_export(source, tmp_path / "wbops.db")


def test_stage_wb_export_rejects_non_string_source_and_non_finite_json(tmp_path):
    source = tmp_path / "invalid.json"
    write_export(source, export_payload(source=["wildberries_statistics_sales"]))
    with pytest.raises(ValueError, match="Unsupported Wildberries source"):
        stage_wb_export(source, tmp_path / "wbops.db")

    source.write_text('{"value": NaN}', encoding="utf-8")
    with pytest.raises(ValueError, match="finite numbers"):
        stage_wb_export(source, tmp_path / "wbops.db")


def test_stage_wb_export_rejects_files_over_size_limit(tmp_path, monkeypatch):
    from wbops import staging

    source = tmp_path / "oversized.json"
    source.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(staging, "MAX_EXPORT_BYTES", 1)
    with pytest.raises(ValueError, match="size limit"):
        stage_wb_export(source, tmp_path / "wbops.db")



def test_staging_normalizes_fetch_timestamps_to_utc_before_aggregation(tmp_path):
    source = tmp_path / "page.json"
    database = tmp_path / "wbops.db"

    first_payload = export_payload(
        fetched_at="2026-12-17T15:00:00+03:00",
        request={"dateFrom": "2026-12-01T00:00:00", "flag": 0},
    )
    write_export(source, first_payload)
    stage_wb_export(source, database)

    second_payload = export_payload(
        fetched_at="2026-12-17T11:30:00+00:00",
        request={"dateFrom": "2026-12-02T00:00:00", "flag": 0},
    )
    write_export(source, second_payload)
    stage_wb_export(source, database)

    summary = get_staging_summary(database)
    assert summary["page_count"] == 2
    assert summary["last_fetched_at"] == "2026-12-17T12:00:00+00:00"

def test_list_staged_pages_filters_and_returns_metadata_without_raw_items(tmp_path):
    source = tmp_path / "page.json"
    database = tmp_path / "wbops.db"
    sales_payload = export_payload(
        request={"dateFrom": "2026-12-01T00:00:00", "flag": 0},
        items=[{"srid": "private-order-id", "nmId": 123}],
    )
    write_export(source, sales_payload)
    stage_wb_export(source, database)

    orders_payload = export_payload(
        source="wildberries_statistics_orders",
        request={"dateFrom": "2026-12-02T00:00:00", "flag": 1},
        items=[{"srid": "private-order-id-2", "nmId": 456}],
    )
    write_export(source, orders_payload)
    stage_wb_export(source, database)

    result = list_staged_pages(
        database,
        source="wildberries_statistics_sales",
        limit=10,
    )

    assert result["source_filter"] == "wildberries_statistics_sales"
    assert result["limit"] == 10
    assert result["page_count"] == 1
    page = result["pages"][0]
    assert page["source"] == "wildberries_statistics_sales"
    assert page["request"] == {"dateFrom": "2026-12-01T00:00:00", "flag": 0}
    assert len(page["page_sha256"]) == 64
    assert page["row_count"] == 1
    assert "payload_json" not in page
    assert "items" not in page
    assert "private-order-id" not in json.dumps(page)


def test_list_staged_pages_limits_results_and_validates_filters(tmp_path):
    source = tmp_path / "page.json"
    database = tmp_path / "wbops.db"
    for offset in range(3):
        payload = export_payload(
            request={"dateFrom": f"2026-12-0{offset + 1}T00:00:00", "flag": 0},
        )
        write_export(source, payload)
        stage_wb_export(source, database)

    assert list_staged_pages(database, limit=2)["page_count"] == 2
    with pytest.raises(ValueError, match="Unsupported Wildberries source filter"):
        list_staged_pages(database, source="unknown")
    for invalid_limit in (0, 501, True, 1.5):
        with pytest.raises(ValueError, match="limit must be an integer"):
            list_staged_pages(database, limit=invalid_limit)


def test_staging_cli_prints_only_filtered_page_metadata(tmp_path, monkeypatch, capsys):
    import sys

    from wbops.cli import main

    source = tmp_path / "page.json"
    database = tmp_path / "wbops.db"
    payload = export_payload(
        items=[{"srid": "must-not-be-printed", "nmId": 123}],
        request={"dateFrom": "2026-12-01T00:00:00", "flag": 0},
    )
    write_export(source, payload)
    stage_wb_export(source, database)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "wbops",
            "--db",
            str(database),
            "staging",
            "--source",
            "wildberries_statistics_sales",
            "--limit",
            "25",
        ],
    )

    main()

    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["page_count"] == 1
    assert result["pages"][0]["request"]["flag"] == 0
    assert len(result["pages"][0]["page_sha256"]) == 64
    assert "must-not-be-printed" not in output
    assert "payload_json" not in output


CANONICAL_TABLES = (
    "products",
    "sales",
    "orders",
    "stock_snapshots",
    "inventory_movements",
    "dataset_meta",
)


def canonical_snapshot(database):
    """Capture canonical business rows and provenance metadata in stable order."""
    with connect(database) as connection:
        return {
            table: [
                tuple(row)
                for row in connection.execute(
                    f"SELECT * FROM {table} ORDER BY rowid"
                ).fetchall()
            ]
            for table in CANONICAL_TABLES
        }


def test_raw_staging_does_not_mutate_accepted_canonical_dataset(loaded_db, tmp_path):
    from wbops.db import get_summary

    before_rows = canonical_snapshot(loaded_db)
    before_summary = get_summary(loaded_db)
    source = tmp_path / "api-sales.json"
    write_export(source, export_payload())

    result = stage_wb_export(source, loaded_db)

    assert result["status"] == "staged"
    assert canonical_snapshot(loaded_db) == before_rows
    assert get_summary(loaded_db) == before_summary
    with connect(loaded_db) as connection:
        staged_count = connection.execute(
            "SELECT COUNT(*) AS total FROM api_staging_pages"
        ).fetchone()["total"]
    assert staged_count == 1


def test_malformed_raw_api_export_cannot_mutate_accepted_canonical_dataset(
    loaded_db, tmp_path
):
    before_rows = canonical_snapshot(loaded_db)
    source = tmp_path / "malformed-api-export.json"
    source.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(ValueError, match="valid UTF-8 JSON"):
        stage_wb_export(source, loaded_db)

    assert canonical_snapshot(loaded_db) == before_rows
    with connect(loaded_db) as connection:
        staged_count = connection.execute(
            "SELECT COUNT(*) AS total FROM api_staging_pages"
        ).fetchone()["total"]
    assert staged_count == 0



def test_legacy_staging_schema_migrates_and_preserves_existing_pages(tmp_path):
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE api_staging_pages (
                page_sha256 TEXT PRIMARY KEY CHECK (length(page_sha256) = 64),
                source TEXT NOT NULL CHECK (
                    source IN (
                        'wildberries_statistics_orders',
                        'wildberries_statistics_sales',
                        'wildberries_analytics_wb_warehouses',
                        'wildberries_analytics_seller_warehouses'
                    )
                ),
                fetched_at TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                row_count INTEGER NOT NULL CHECK (row_count >= 0),
                request_json TEXT NOT NULL,
                payload_json TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO api_staging_pages
                (page_sha256, source, fetched_at, imported_at, row_count, request_json, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "a" * 64,
                "wildberries_statistics_sales",
                "2026-12-17T10:00:00+00:00",
                "2026-12-17T10:01:00+00:00",
                1,
                '{"dateFrom":"2026-12-17"}',
                '{"items":[{"saleID":"legacy-row"}]}',
            ),
        )

    init_db(database)
    with connect(database) as connection:
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='api_staging_pages'"
        ).fetchone()["sql"]
        preserved = connection.execute(
            "SELECT page_sha256, source, payload_json FROM api_staging_pages"
        ).fetchone()

    assert "wildberries_analytics_order_feed" in schema
    assert preserved["page_sha256"] == "a" * 64
    assert preserved["source"] == "wildberries_statistics_sales"
    assert json.loads(preserved["payload_json"])["items"][0]["saleID"] == "legacy-row"

    export = tmp_path / "order-feed.json"
    write_export(
        export,
        export_payload(
            source="wildberries_analytics_order_feed",
            request={
                "selectedPeriod": {
                    "start": "2026-12-17T00:00:00+03:00",
                    "end": "2026-12-18T00:00:00+03:00",
                },
                "pagination": {"offset": 0, "limit": 50},
            },
            items=[{"srid": "new-order", "status": "created"}],
            row_count=1,
            currency="RUB",
            snapshot_time="2026-12-18T07:00:00Z",
        ),
    )
    result = stage_wb_export(export, database, account_scope="seller-main")
    assert result["status"] == "staged"
    assert get_staging_summary(database)["page_count"] == 2
