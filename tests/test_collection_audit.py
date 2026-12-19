from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from wbops.collection import collect_wildberries_pages
from wbops.collection_audit import audit_collection_integrity
from wbops.db import connect
from wbops.providers.wildberries import CursorPage


INITIAL_CURSOR = "2026-12-18T00:00:00"
NEXT_CURSOR = "2026-12-18T12:00:00"


class FakeClock:
    def __init__(self):
        self.current = datetime(2026, 12, 19, 8, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


class FakeClient:
    def __init__(self, pages: dict[str, CursorPage]):
        self.pages = pages

    def fetch_orders_page(self, date_from, *, flag=0):
        return self.pages[date_from]


def stats_order(srid: str) -> dict:
    return {
        "srid": srid,
        "nmId": 1001,
        "supplierArticle": "SKU-001",
        "date": "2026-12-18T10:00:00",
        "lastChangeDate": "2026-12-18T11:00:00",
        "isCancel": False,
        "warehouseName": "Коледино",
    }


def collect_fixture(database, pages: dict[str, CursorPage]) -> None:
    clock = FakeClock()
    collect_wildberries_pages(
        FakeClient(pages),
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=INITIAL_CURSOR,
        max_pages=10,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )


def one_page_fixture(database) -> None:
    collect_fixture(
        database,
        {
            INITIAL_CURSOR: CursorPage(
                items=[stats_order("audit-order-001")],
                next_date_from=None,
            )
        },
    )


def test_collection_audit_accepts_a_consistent_completed_walk(tmp_path):
    database = tmp_path / "wbops.db"
    one_page_fixture(database)

    audit = audit_collection_integrity(database)

    assert audit["audit_status"] == "clean"
    assert audit["run_count"] == 1
    assert audit["incomplete_run_count"] == 0
    assert audit["checked_page_count"] == 1
    assert audit["checked_record_count"] == 1
    assert audit["issue_count"] == 0
    assert audit["by_source"][0]["source"] == "wildberries_statistics_orders"


def test_collection_audit_detects_cursor_counter_drift(tmp_path):
    database = tmp_path / "wbops.db"
    one_page_fixture(database)
    with connect(database) as connection:
        connection.execute(
            """
            UPDATE wb_collection_cursors
            SET page_count = page_count + 1,
                record_count = record_count + 1
            """
        )

    audit = audit_collection_integrity(database)

    assert audit["audit_status"] == "issues_found"
    assert {
        item["code"] for item in audit["issue_code_counts"]
    } >= {"cursor_page_count_mismatch", "cursor_record_count_mismatch"}


def test_collection_audit_detects_raw_payload_checksum_drift(tmp_path):
    database = tmp_path / "wbops.db"
    one_page_fixture(database)
    with connect(database) as connection:
        row = connection.execute(
            "SELECT page_sha256, payload_json FROM api_staging_pages"
        ).fetchone()
        payload = json.loads(row["payload_json"])
        payload["items"][0]["warehouseName"] = "Изменённый склад"
        connection.execute(
            "UPDATE api_staging_pages SET payload_json = ? WHERE page_sha256 = ?",
            (
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                row["page_sha256"],
            ),
        )

    audit = audit_collection_integrity(database)

    assert "raw_page_checksum_mismatch" in {
        item["code"] for item in audit["issue_code_counts"]
    }


def test_collection_audit_detects_journal_to_raw_row_count_drift(tmp_path):
    database = tmp_path / "wbops.db"
    one_page_fixture(database)
    with connect(database) as connection:
        connection.execute("UPDATE api_staging_pages SET row_count = 2")

    audit = audit_collection_integrity(database)

    assert "journal_staged_row_count_mismatch" in {
        item["code"] for item in audit["issue_code_counts"]
    }


def test_collection_audit_detects_a_missing_page_in_cursor_chain(tmp_path):
    database = tmp_path / "wbops.db"
    collect_fixture(
        database,
        {
            INITIAL_CURSOR: CursorPage(
                items=[stats_order("audit-order-001")],
                next_date_from=NEXT_CURSOR,
            ),
            NEXT_CURSOR: CursorPage(
                items=[stats_order("audit-order-002")],
                next_date_from=None,
            ),
        },
    )
    with connect(database) as connection:
        first = connection.execute(
            "SELECT rowid FROM wb_collection_pages ORDER BY rowid LIMIT 1"
        ).fetchone()
        connection.execute(
            "DELETE FROM wb_collection_pages WHERE rowid = ?", (first["rowid"],)
        )

    audit = audit_collection_integrity(database)

    assert {
        item["code"] for item in audit["issue_code_counts"]
    } >= {
        "cursor_page_count_mismatch",
        "cursor_record_count_mismatch",
        "cursor_chain_start_mismatch",
    }
