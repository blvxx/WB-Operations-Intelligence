from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from wbops.collection import (
    collect_wildberries_pages,
    get_collection_summary,
    rate_limit_interval,
)
from wbops.db import connect
from wbops.providers.wildberries import (
    CursorPage,
    OffsetPage,
    OrderFeedPage,
    WildberriesAPIError,
)


class FakeClock:
    def __init__(self):
        self.current = datetime(2026, 12, 19, 8, 0, tzinfo=UTC)
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.current += timedelta(seconds=seconds)


class FakeClient:
    def __init__(self):
        self.order_pages: dict[str, CursorPage] = {}
        self.sales_pages: dict[str, CursorPage] = {}
        self.stock_pages: dict[int, OffsetPage] = {}
        self.order_feed_pages: dict[int, OrderFeedPage] = {}
        self.calls: list[tuple[str, object]] = []
        self.failure_once: Exception | None = None
        self.failure_sequence: list[Exception] = []

    def fetch_orders_page(self, date_from, *, flag=0):
        self.calls.append(("orders", date_from))
        if self.failure_sequence:
            raise self.failure_sequence.pop(0)
        if self.failure_once is not None:
            error, self.failure_once = self.failure_once, None
            raise error
        return self.order_pages[date_from]

    def fetch_sales_page(self, date_from, *, flag=0):
        self.calls.append(("sales", date_from))
        return self.sales_pages[date_from]

    def fetch_wb_stocks_page(self, *, nm_ids=None, limit=250000, offset=0):
        self.calls.append(("wb-stocks", offset))
        return self.stock_pages[offset]

    def fetch_seller_stocks_page(self, *, nm_ids=None, limit=250000, offset=0):
        self.calls.append(("seller-stocks", offset))
        return self.stock_pages[offset]

    def fetch_order_feed_page(
        self,
        start,
        end,
        *,
        offset=0,
        limit=50,
        snapshot_time=None,
        nm_ids=None,
        subject_ids=None,
        brand_names=None,
        tag_ids=None,
    ):
        self.calls.append(("order-feed", (offset, snapshot_time)))
        return self.order_feed_pages[offset]


def stats_order(srid: str, nm_id: int = 1001):
    return {
        "srid": srid,
        "nmId": nm_id,
        "supplierArticle": "SKU-001",
        "date": "2026-12-18T10:00:00",
        "lastChangeDate": "2026-12-18T11:00:00",
        "isCancel": False,
        "warehouseName": "Коледино",
    }


def stock_row(warehouse_id: int = 77):
    return {
        "nmId": 1001,
        "chrtId": 2001,
        "warehouseId": warehouse_id,
        "warehouseName": "Склад WB",
        "regionName": "Московская область",
        "quantity": 17,
        "inWayToClient": 3,
        "inWayFromClient": 1,
    }


def order_feed_row():
    return {
        "srid": "order-feed-001",
        "nmId": 1001,
        "chrtId": 2001,
        "createdAt": "2026-12-18T10:00:00+03:00",
        "updatedAt": "2026-12-18T11:00:00+03:00",
        "status": "created",
        "sellerPrice": 1500,
        "isMp": False,
        "isB2b": False,
    }


def test_statistics_collection_resumes_from_persisted_last_change_cursor(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    first_cursor = "2026-12-18T12:00:00"
    initial = "2026-12-18T00:00:00"
    client.order_pages = {
        initial: CursorPage(
            items=[stats_order("stats-order-001")],
            next_date_from=first_cursor,
        ),
        first_cursor: CursorPage(
            items=[stats_order("stats-order-002", 1002)],
            next_date_from=None,
        ),
    }
    clock = FakeClock()

    first = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )

    assert first["status"] == "limit_reached"
    assert first["page_count"] == 1
    assert first["next_cursor"] == {"date_from": first_cursor, "flag": 0}
    assert client.calls == [("orders", initial)]

    resumed = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=5,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )

    assert resumed["status"] == "complete"
    assert resumed["page_count"] == 2
    assert resumed["record_count"] == 2
    assert client.calls == [("orders", initial), ("orders", first_cursor)]
    assert clock.sleeps == [60]
    with connect(database) as connection:
        state = connection.execute(
            "SELECT status, page_count, record_count, cursor_json FROM wb_collection_cursors"
        ).fetchone()
        typed_rows = connection.execute(
            "SELECT COUNT(*) FROM wb_source_landing_rows"
        ).fetchone()[0]
    assert state["status"] == "complete"
    assert state["page_count"] == 2
    assert state["record_count"] == 2
    assert state["cursor_json"] is None
    assert typed_rows == 2

    again = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )
    assert again["status"] == "already_complete"
    assert len(client.calls) == 2


def test_order_feed_collection_reuses_snapshot_until_empty_page(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    snapshot = "2026-12-19T07:00:00Z"
    first_request = {
        "selectedPeriod": {
            "start": "2026-12-18T00:00:00+03:00",
            "end": "2026-12-19T00:00:00+03:00",
        },
        "pagination": {"offset": 0, "limit": 1},
    }
    second_request = {
        **first_request,
        "pagination": {
            "snapshotTime": snapshot,
            "offset": 1,
            "limit": 1,
        },
    }
    client.order_feed_pages = {
        0: OrderFeedPage(
            items=[order_feed_row()],
            snapshot_time=snapshot,
            currency="RUB",
            next_offset=1,
            request=first_request,
        ),
        1: OrderFeedPage(
            items=[],
            snapshot_time=snapshot,
            currency="RUB",
            next_offset=None,
            request=second_request,
        ),
    }
    clock = FakeClock()

    result = collect_wildberries_pages(
        client,
        source="wildberries_analytics_order_feed",
        account_scope="seller-main",
        token_type="service",
        db_path=database,
        start="2026-12-18T00:00:00+03:00",
        end="2026-12-19T00:00:00+03:00",
        limit=1,
        max_pages=5,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )

    assert result["status"] == "complete"
    assert result["page_count"] == 2
    assert result["record_count"] == 1
    assert client.calls == [
        ("order-feed", (0, None)),
        ("order-feed", (1, snapshot)),
    ]
    assert clock.sleeps == [60]
    with connect(database) as connection:
        pages = connection.execute(
            "SELECT snapshot_time, currency, page_offset FROM wb_order_feed_snapshots "
            "ORDER BY page_offset"
        ).fetchall()
    assert [(row["snapshot_time"], row["currency"], row["page_offset"]) for row in pages] == [
        (snapshot, "RUB", 0),
        (snapshot, "RUB", 1),
    ]


def test_stock_collection_uses_offset_pagination_and_twenty_second_pacing(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    client.stock_pages = {
        0: OffsetPage(items=[stock_row()], next_offset=1),
        1: OffsetPage(items=[], next_offset=None),
    }
    clock = FakeClock()

    result = collect_wildberries_pages(
        client,
        source="wildberries_analytics_wb_warehouses",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        limit=1,
        max_pages=5,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )

    assert result["status"] == "complete"
    assert result["record_count"] == 1
    assert client.calls == [("wb-stocks", 0), ("wb-stocks", 1)]
    assert clock.sleeps == [20]
    with connect(database) as connection:
        row = connection.execute(
            "SELECT source_quantity, in_way_to_client, in_way_from_client "
            "FROM wb_source_landing_rows"
        ).fetchone()
    assert tuple(row) == (17, 3, 1)


def test_failed_api_request_is_paced_after_restart_and_cursor_is_preserved(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    initial = "2026-12-18T00:00:00"
    client.failure_sequence = [
        WildberriesAPIError(
            429,
            "/api/v1/supplier/orders",
            "rate limit exceeded",
            retry_after_seconds=120,
        )
        for _ in range(3)
    ]
    clock = FakeClock()

    with pytest.raises(WildberriesAPIError):
        collect_wildberries_pages(
            client,
            source="wildberries_statistics_orders",
            account_scope="seller-main",
            token_type="personal",
            db_path=database,
            date_from=initial,
            max_pages=1,
            sleep_fn=clock.sleep,
            now_fn=clock.now,
        )

    with connect(database) as connection:
        state = connection.execute(
            "SELECT status, cursor_json, last_request_at, retry_not_before_at, "
            "last_fetched_at, last_error FROM wb_collection_cursors"
        ).fetchone()
    assert state["status"] == "paused"
    assert json.loads(state["cursor_json"]) == {"date_from": initial, "flag": 0}
    assert state["last_request_at"] is not None
    assert state["retry_not_before_at"] is not None
    assert state["last_fetched_at"] is None
    assert "rate limit exceeded" in state["last_error"]

    client.order_pages[initial] = CursorPage(items=[], next_date_from=None)
    resumed = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )

    assert resumed["status"] == "complete"
    assert clock.sleeps == [120, 120, 120]
    with connect(database) as connection:
        retry_deadline = connection.execute(
            "SELECT retry_not_before_at FROM wb_collection_cursors"
        ).fetchone()[0]
    assert retry_deadline is None


def test_rate_limit_intervals_match_source_and_token_categories():
    assert rate_limit_interval("wildberries_statistics_orders", "personal") == 60
    assert rate_limit_interval("wildberries_statistics_orders", "base_with_secret") == 60
    assert rate_limit_interval("wildberries_statistics_orders", "base") == 10800
    assert rate_limit_interval("wildberries_statistics_sales", "base") == 7200
    assert rate_limit_interval("wildberries_analytics_order_feed", "base") == 10800
    assert rate_limit_interval("wildberries_analytics_wb_warehouses", "service") == 20
    with pytest.raises(ValueError, match="not available"):
        rate_limit_interval("wildberries_analytics_seller_warehouses", "base")


def test_collection_summary_contains_aggregates_only(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    initial = "2026-12-18T00:00:00"
    client.order_pages[initial] = CursorPage(items=[], next_date_from=None)

    collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-private-alias",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
    )

    summary = get_collection_summary(database)
    rendered = json.dumps(summary)
    assert summary["run_count"] == 1
    assert summary["by_source"][0]["source"] == "wildberries_statistics_orders"
    assert "seller-private-alias" not in rendered
    assert initial not in rendered


def test_collection_rejects_bad_scope_and_page_limit_before_network(tmp_path):
    client = FakeClient()
    with pytest.raises(ValueError, match="account-scope"):
        collect_wildberries_pages(
            client,
            source="wildberries_statistics_orders",
            account_scope="bad scope",
            token_type="personal",
            db_path=tmp_path / "wbops.db",
            date_from="2026-12-18T00:00:00",
        )
    with pytest.raises(ValueError, match="max_pages"):
        collect_wildberries_pages(
            client,
            source="wildberries_statistics_orders",
            account_scope="seller-main",
            token_type="personal",
            db_path=tmp_path / "wbops.db",
            date_from="2026-12-18T00:00:00",
            max_pages=0,
        )
    assert client.calls == []



def test_replayed_page_after_crash_is_not_counted_twice(tmp_path, monkeypatch):
    import wbops.collection as collection

    database = tmp_path / "wbops.db"
    client = FakeClient()
    initial = "2026-12-18T00:00:00"
    next_cursor = "2026-12-18T12:00:00"
    page = CursorPage(
        items=[stats_order("crash-safe-order")],
        next_date_from=next_cursor,
    )
    client.order_pages = {initial: page}
    clock = FakeClock()
    original_save = collection._save_state
    interrupted = False

    def interrupt_after_page_record(*args, **kwargs):
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            raise KeyboardInterrupt("simulated process termination")
        return original_save(*args, **kwargs)

    monkeypatch.setattr(collection, "_save_state", interrupt_after_page_record)
    with pytest.raises(KeyboardInterrupt):
        collect_wildberries_pages(
            client,
            source="wildberries_statistics_orders",
            account_scope="seller-main",
            token_type="personal",
            db_path=database,
            date_from=initial,
            max_pages=1,
            sleep_fn=clock.sleep,
            now_fn=clock.now,
        )

    with connect(database) as connection:
        recorded_pages = connection.execute(
            "SELECT COUNT(*) FROM wb_collection_pages"
        ).fetchone()[0]
        cursor = connection.execute(
            "SELECT cursor_json FROM wb_collection_cursors"
        ).fetchone()[0]
    assert recorded_pages == 1
    assert json.loads(cursor) == {"date_from": initial, "flag": 0}

    monkeypatch.setattr(collection, "_save_state", original_save)
    replayed = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )

    assert replayed["status"] == "limit_reached"
    assert replayed["page_count"] == 1
    assert replayed["record_count"] == 1
    assert client.calls == [("orders", initial), ("orders", initial)]
    assert clock.sleeps == [60]
    with connect(database) as connection:
        recorded_pages = connection.execute(
            "SELECT COUNT(*) FROM wb_collection_pages"
        ).fetchone()[0]
        raw_pages = connection.execute(
            "SELECT COUNT(*) FROM api_staging_pages"
        ).fetchone()[0]
    assert recorded_pages == 1
    assert raw_pages == 1



def test_statistics_cursor_moving_backwards_stops_the_page_walk(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    current = "2026-12-18T12:00:00"
    client.order_pages[current] = CursorPage(
        items=[stats_order("backwards-cursor-order")],
        next_date_from="2026-12-18T11:00:00",
    )

    result = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=current,
        max_pages=5,
    )

    assert result["status"] == "cursor_stalled"
    assert result["next_cursor"] == {"date_from": current, "flag": 0}
    assert client.calls == [("orders", current)]


def test_order_feed_snapshot_change_pauses_without_advancing_cursor(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    original_snapshot = "2026-12-19T07:00:00Z"
    changed_snapshot = "2026-12-19T07:05:00Z"
    first_request = {
        "selectedPeriod": {
            "start": "2026-12-18T00:00:00+03:00",
            "end": "2026-12-19T00:00:00+03:00",
        },
        "pagination": {"offset": 0, "limit": 1},
    }
    client.order_feed_pages = {
        0: OrderFeedPage(
            items=[order_feed_row()],
            snapshot_time=original_snapshot,
            currency="RUB",
            next_offset=1,
            request=first_request,
        ),
        1: OrderFeedPage(
            items=[order_feed_row()],
            snapshot_time=changed_snapshot,
            currency="RUB",
            next_offset=2,
            request={
                **first_request,
                "pagination": {
                    "snapshotTime": original_snapshot,
                    "offset": 1,
                    "limit": 1,
                },
            },
        ),
    }
    clock = FakeClock()

    with pytest.raises(WildberriesAPIError, match="snapshotTime changed"):
        collect_wildberries_pages(
            client,
            source="wildberries_analytics_order_feed",
            account_scope="seller-main",
            token_type="service",
            db_path=database,
            start="2026-12-18T00:00:00+03:00",
            end="2026-12-19T00:00:00+03:00",
            limit=1,
            max_pages=5,
            sleep_fn=clock.sleep,
            now_fn=clock.now,
        )

    with connect(database) as connection:
        state = connection.execute(
            "SELECT status, cursor_json, page_count, record_count "
            "FROM wb_collection_cursors"
        ).fetchone()
        raw_pages = connection.execute(
            "SELECT COUNT(*) FROM api_staging_pages"
        ).fetchone()[0]
    assert state["status"] == "paused"
    assert json.loads(state["cursor_json"]) == {
        "offset": 1,
        "snapshot_time": original_snapshot,
    }
    assert state["page_count"] == 1
    assert state["record_count"] == 1
    assert raw_pages == 1



def test_statistics_cursor_comparison_handles_offset_and_moscow_naive_timestamp(tmp_path):
    client = FakeClient()
    database = tmp_path / "wbops.db"
    initial = "2026-12-18T12:00:00+03:00"
    next_cursor = "2026-12-18T12:30:00"
    client.order_pages[initial] = CursorPage(
        items=[stats_order("mixed-timezone-order")],
        next_date_from=next_cursor,
    )

    result = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
    )

    assert result["status"] == "limit_reached"
    assert result["next_cursor"] == {"date_from": next_cursor, "flag": 0}



def test_collection_retries_429_using_retry_after_before_success(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    initial = "2026-12-18T00:00:00"
    client.failure_sequence = [
        WildberriesAPIError(
            429,
            "/api/v1/supplier/orders",
            "rate limit exceeded",
            retry_after_seconds=75,
        )
    ]
    client.order_pages[initial] = CursorPage(items=[], next_date_from=None)
    clock = FakeClock()

    result = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )

    assert result["status"] == "complete"
    assert client.calls == [("orders", initial), ("orders", initial)]
    assert clock.sleeps == [75]
    with connect(database) as connection:
        state = connection.execute(
            "SELECT retry_not_before_at, last_request_at FROM wb_collection_cursors"
        ).fetchone()
    assert state["retry_not_before_at"] is None
    assert state["last_request_at"] == "2026-12-19T08:01:15+00:00"


def test_collection_retries_server_error_without_bypassing_static_token_pacing(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    initial = "2026-12-18T00:00:00"
    client.failure_sequence = [
        WildberriesAPIError(503, "/api/v1/supplier/orders", "upstream unavailable")
    ]
    client.order_pages[initial] = CursorPage(items=[], next_date_from=None)
    clock = FakeClock()

    result = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )

    assert result["status"] == "complete"
    assert client.calls == [("orders", initial), ("orders", initial)]
    assert clock.sleeps == [1, 59]



def test_collection_summary_flags_stale_completed_sync(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    initial = "2026-12-18T00:00:00"
    client.order_pages[initial] = CursorPage(items=[], next_date_from=None)
    clock = FakeClock()

    result = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-private-alias",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )
    assert result["status"] == "complete"

    summary = get_collection_summary(
        database,
        now=clock.now() + timedelta(hours=25),
    )
    latest = summary["latest_by_source"][0]

    assert latest["health_status"] == "stale"
    assert latest["freshness_status"] == "stale"
    assert latest["warning_codes"] == ["stale_data"]
    assert latest["age_seconds"] == 25 * 60 * 60
    assert summary["warning_count"] == 1
    rendered = json.dumps(summary)
    assert "seller-private-alias" not in rendered
    assert initial not in rendered


def test_collection_summary_marks_page_budget_as_partial(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    initial = "2026-12-18T00:00:00"
    next_cursor = "2026-12-18T12:00:00"
    client.order_pages[initial] = CursorPage(
        items=[stats_order("partial-page-order")],
        next_date_from=next_cursor,
    )
    clock = FakeClock()

    result = collect_wildberries_pages(
        client,
        source="wildberries_statistics_orders",
        account_scope="seller-main",
        token_type="personal",
        db_path=database,
        date_from=initial,
        max_pages=1,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )
    summary = get_collection_summary(database, now=clock.now())
    latest = summary["latest_by_source"][0]

    assert result["status"] == "limit_reached"
    assert latest["status"] == "limit_reached"
    assert latest["health_status"] == "partial"
    assert latest["freshness_status"] == "fresh"
    assert latest["has_more_pages"] is True
    assert latest["warning_codes"] == ["page_budget_reached"]


def test_collection_summary_marks_old_in_progress_run_as_interrupted(tmp_path):
    database = tmp_path / "wbops.db"
    client = FakeClient()
    initial = "2026-12-18T00:00:00"
    next_cursor = "2026-12-18T12:00:00"
    client.order_pages[initial] = CursorPage(
        items=[stats_order("interrupted-page-order")],
        next_date_from=next_cursor,
    )
    clock = FakeClock()

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt("simulated stop")

    import wbops.collection as collection

    original_save = collection._save_state

    def interrupt_after_record(*args, **kwargs):
        if kwargs.get("status") == "limit_reached":
            raise KeyboardInterrupt("simulated stop after page")
        return original_save(*args, **kwargs)

    # The page is recorded before the cursor checkpoint, leaving a recoverable
    # in-progress journal just as it would be after an abrupt process stop.
    from unittest.mock import patch

    with patch("wbops.collection._save_state", side_effect=interrupt_after_record):
        with pytest.raises(KeyboardInterrupt):
            collect_wildberries_pages(
                client,
                source="wildberries_statistics_orders",
                account_scope="seller-main",
                token_type="personal",
                db_path=database,
                date_from=initial,
                max_pages=1,
                sleep_fn=clock.sleep,
                now_fn=clock.now,
            )

    summary = get_collection_summary(
        database,
        now=datetime.now(UTC) + timedelta(minutes=20),
    )
    latest = summary["latest_by_source"][0]
    assert latest["status"] == "in_progress"
    assert latest["health_status"] == "interrupted"
    assert latest["warning_codes"] == ["collection_may_be_interrupted"]
