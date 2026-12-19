"""Resumable, rate-limit-aware read-only Wildberries page collection."""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any

from wbops.db import connect, init_db
from wbops.order_feed_staging import ACCOUNT_SCOPE_RE
from wbops.providers.wildberries import (
    WildberriesAPIError,
    WildberriesClient,
)
from wbops.staging import stage_wb_export

COLLECTABLE_SOURCES = {
    "wildberries_statistics_orders",
    "wildberries_statistics_sales",
    "wildberries_analytics_wb_warehouses",
    "wildberries_analytics_seller_warehouses",
    "wildberries_analytics_order_feed",
}
COLLECTION_STATUSES = {
    "in_progress",
    "complete",
    "limit_reached",
    "cursor_stalled",
    "paused",
}
MAX_COLLECTION_PAGES = 500
MAX_REQUEST_ATTEMPTS = 3
MAX_RETRY_BACKOFF_SECONDS = 30

COLLECTION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS wb_collection_cursors (
    source TEXT NOT NULL,
    account_scope TEXT NOT NULL,
    query_sha256 TEXT NOT NULL CHECK (length(query_sha256) = 64),
    query_json TEXT NOT NULL,
    cursor_json TEXT,
    status TEXT NOT NULL CHECK (status IN (
        'in_progress', 'complete', 'limit_reached', 'cursor_stalled', 'paused'
    )),
    page_count INTEGER NOT NULL DEFAULT 0 CHECK (page_count >= 0),
    record_count INTEGER NOT NULL DEFAULT 0 CHECK (record_count >= 0),
    last_page_sha256 TEXT,
    last_fetched_at TEXT,
    last_request_at TEXT,
    retry_not_before_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (source, account_scope, query_sha256)
);

CREATE INDEX IF NOT EXISTS idx_wb_collection_source_status
    ON wb_collection_cursors(source, status, updated_at);

CREATE TABLE IF NOT EXISTS wb_collection_pages (
    source TEXT NOT NULL,
    account_scope TEXT NOT NULL,
    query_sha256 TEXT NOT NULL,
    page_sha256 TEXT NOT NULL,
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    fetched_at TEXT NOT NULL,
    cursor_before_json TEXT NOT NULL,
    cursor_after_json TEXT,
    PRIMARY KEY (source, account_scope, query_sha256, page_sha256),
    FOREIGN KEY (source, account_scope, query_sha256)
        REFERENCES wb_collection_cursors(source, account_scope, query_sha256)
        ON DELETE CASCADE,
    FOREIGN KEY (page_sha256)
        REFERENCES api_staging_pages(page_sha256) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_wb_collection_pages_query
    ON wb_collection_pages(source, account_scope, query_sha256, fetched_at);
"""


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _query_hash(source: str, account_scope: str, parameters: dict[str, Any]) -> tuple[str, str]:
    query = {"source": source, "account_scope": account_scope, "parameters": parameters}
    query_json = _canonical_json(query)
    return hashlib.sha256(query_json.encode("utf-8")).hexdigest(), query_json


def rate_limit_interval(source: str, token_type: str) -> int:
    """Return the documented minimum spacing between requests for this method/token type."""
    allowed_token_types = {"personal", "service", "base_with_secret", "base"}
    if token_type not in allowed_token_types:
        raise ValueError(f"Unsupported token type: {token_type!r}")

    if source in {
        "wildberries_analytics_wb_warehouses",
        "wildberries_analytics_seller_warehouses",
    }:
        if token_type == "base":
            raise ValueError(
                "Current Stocks Report is not available for a Base token without secret"
            )
        return 20

    if source == "wildberries_statistics_orders":
        return 3 * 60 * 60 if token_type == "base" else 60
    if source == "wildberries_statistics_sales":
        return 2 * 60 * 60 if token_type == "base" else 60
    if source == "wildberries_analytics_order_feed":
        return 3 * 60 * 60 if token_type == "base" else 60
    raise ValueError(f"Unsupported Wildberries collection source: {source!r}")


def _cursor_advances(
    source: str,
    current: dict[str, Any],
    following: dict[str, Any],
) -> bool:
    """Reject repeated/backward cursors; Statistics timestamps must be comparable."""
    if following == current:
        return False
    if source in {"wildberries_statistics_orders", "wildberries_statistics_sales"}:
        current_value = current.get("date_from")
        next_value = following.get("date_from")
        if not isinstance(current_value, str) or not isinstance(next_value, str):
            return False
        try:
            current_dt = datetime.fromisoformat(current_value.replace("Z", "+00:00"))
            next_dt = datetime.fromisoformat(next_value.replace("Z", "+00:00"))
        except ValueError:
            return False
        # Main Reports date/dateFrom values use Moscow time (UTC+03:00) when
        # the provider omits an explicit offset. Convert both to UTC for comparison.
        moscow = timezone(timedelta(hours=3))
        if current_dt.tzinfo is None:
            current_dt = current_dt.replace(tzinfo=moscow)
        if next_dt.tzinfo is None:
            next_dt = next_dt.replace(tzinfo=moscow)
        return next_dt.astimezone(UTC) > current_dt.astimezone(UTC)
    if "offset" in current and "offset" in following:
        return int(following["offset"]) > int(current["offset"])
    return following != current


def _initial_cursor(source: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if source in {"wildberries_statistics_orders", "wildberries_statistics_sales"}:
        return {
            "date_from": parameters["date_from"],
            "flag": parameters["flag"],
        }
    if source == "wildberries_analytics_order_feed":
        return {"offset": 0, "snapshot_time": None}
    return {"offset": 0}


def _create_schema(db_path: str | Path | None) -> None:
    init_db(db_path)
    with connect(db_path) as connection:
        connection.executescript(COLLECTION_SCHEMA_SQL)
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(wb_collection_cursors)"
            ).fetchall()
        }
        if "last_request_at" not in columns:
            connection.execute(
                "ALTER TABLE wb_collection_cursors ADD COLUMN last_request_at TEXT"
            )
        if "retry_not_before_at" not in columns:
            connection.execute(
                "ALTER TABLE wb_collection_cursors ADD COLUMN retry_not_before_at TEXT"
            )


def _load_or_create_state(
    db_path: str | Path | None,
    *,
    source: str,
    account_scope: str,
    query_sha256: str,
    query_json: str,
    initial_cursor: dict[str, Any],
    restart: bool,
) -> dict[str, Any]:
    _create_schema(db_path)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT * FROM wb_collection_cursors
            WHERE source = ? AND account_scope = ? AND query_sha256 = ?
            """,
            (source, account_scope, query_sha256),
        ).fetchone()
        if row is None:
            connection.execute(
                """
                INSERT INTO wb_collection_cursors (
                    source, account_scope, query_sha256, query_json, cursor_json,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'in_progress', ?, ?)
                """,
                (
                    source,
                    account_scope,
                    query_sha256,
                    query_json,
                    _canonical_json(initial_cursor),
                    now,
                    now,
                ),
            )
        elif restart:
            connection.execute(
                """
                DELETE FROM wb_collection_pages
                WHERE source = ? AND account_scope = ? AND query_sha256 = ?
                """,
                (source, account_scope, query_sha256),
            )
            connection.execute(
                """
                UPDATE wb_collection_cursors
                SET query_json = ?, cursor_json = ?, status = 'in_progress',
                    page_count = 0, record_count = 0, last_page_sha256 = NULL,
                    last_fetched_at = NULL, last_error = NULL, updated_at = ?
                WHERE source = ? AND account_scope = ? AND query_sha256 = ?
                """,
                (
                    query_json,
                    _canonical_json(initial_cursor),
                    now,
                    source,
                    account_scope,
                    query_sha256,
                ),
            )

        current = connection.execute(
            """
            SELECT * FROM wb_collection_cursors
            WHERE source = ? AND account_scope = ? AND query_sha256 = ?
            """,
            (source, account_scope, query_sha256),
        ).fetchone()
        counts = connection.execute(
            """
            SELECT COUNT(*) AS page_count,
                   COALESCE(SUM(row_count), 0) AS record_count
            FROM wb_collection_pages
            WHERE source = ? AND account_scope = ? AND query_sha256 = ?
            """,
            (source, account_scope, query_sha256),
        ).fetchone()
    state = dict(current)
    state["page_count"] = int(counts["page_count"] or 0)
    state["record_count"] = int(counts["record_count"] or 0)
    state["cursor"] = (
        json.loads(state["cursor_json"]) if state["cursor_json"] else None
    )
    return state


def _record_collection_page(
    db_path: str | Path | None,
    *,
    source: str,
    account_scope: str,
    query_sha256: str,
    page_sha256: str,
    row_count: int,
    fetched_at: str,
    cursor_before: dict[str, Any],
    cursor_after: dict[str, Any] | None,
) -> bool:
    """Record a staged page once so crash recovery cannot inflate page/row counts."""
    with connect(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO wb_collection_pages (
                source, account_scope, query_sha256, page_sha256, row_count,
                fetched_at, cursor_before_json, cursor_after_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source,
                account_scope,
                query_sha256,
                page_sha256,
                row_count,
                fetched_at,
                _canonical_json(cursor_before),
                _canonical_json(cursor_after) if cursor_after is not None else None,
            ),
        )
        return cursor.rowcount == 1


def _collection_counts(
    db_path: str | Path | None,
    *,
    source: str,
    account_scope: str,
    query_sha256: str,
) -> tuple[int, int]:
    with connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) AS page_count,
                   COALESCE(SUM(row_count), 0) AS record_count
            FROM wb_collection_pages
            WHERE source = ? AND account_scope = ? AND query_sha256 = ?
            """,
            (source, account_scope, query_sha256),
        ).fetchone()
    return int(row["page_count"] or 0), int(row["record_count"] or 0)


def _record_request_start(
    db_path: str | Path | None,
    *,
    source: str,
    account_scope: str,
    query_sha256: str,
    requested_at: str,
) -> None:
    """Persist request start before network I/O so an interrupted run still honours limits."""
    with connect(db_path) as connection:
        connection.execute(
            """
            UPDATE wb_collection_cursors
            SET last_request_at = ?, status = 'in_progress',
                updated_at = ?
            WHERE source = ? AND account_scope = ? AND query_sha256 = ?
            """,
            (
                requested_at,
                requested_at,
                source,
                account_scope,
                query_sha256,
            ),
        )


def _wait_until_allowed(
    last_request_at: str | None,
    interval_seconds: int,
    *,
    retry_not_before_at: str | None = None,
    now_fn: Callable[[], datetime],
    sleep_fn: Callable[[float], None],
) -> datetime:
    """Wait for both the documented request interval and any persisted Retry-After deadline."""
    now = now_fn()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now_fn must return a timezone-aware datetime")
    now_utc = now.astimezone(UTC)
    deadlines: list[datetime] = []

    if last_request_at is not None:
        previous = datetime.fromisoformat(last_request_at.replace("Z", "+00:00"))
        if previous.tzinfo is None or previous.utcoffset() is None:
            raise ValueError("Stored collection request timestamp must include a timezone")
        deadlines.append(previous.astimezone(UTC) + timedelta(seconds=interval_seconds))

    if retry_not_before_at is not None:
        retry_deadline = datetime.fromisoformat(
            retry_not_before_at.replace("Z", "+00:00")
        )
        if retry_deadline.tzinfo is None or retry_deadline.utcoffset() is None:
            raise ValueError("Stored retry deadline must include a timezone")
        deadlines.append(retry_deadline.astimezone(UTC))

    deadline = max(deadlines) if deadlines else now_utc
    remaining = max(0.0, (deadline - now_utc).total_seconds())
    if remaining:
        sleep_fn(remaining)
        now = now_fn()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now_fn must return a timezone-aware datetime")
        now_utc = now.astimezone(UTC)
    return now_utc


def _record_retry_deadline(
    db_path: str | Path | None,
    *,
    source: str,
    account_scope: str,
    query_sha256: str,
    retry_not_before_at: str,
) -> None:
    """Persist the provider retry deadline so a restart cannot bypass Retry-After."""
    with connect(db_path) as connection:
        connection.execute(
            """
            UPDATE wb_collection_cursors
            SET retry_not_before_at = ?, updated_at = ?
            WHERE source = ? AND account_scope = ? AND query_sha256 = ?
            """,
            (
                retry_not_before_at,
                datetime.now(UTC).isoformat(timespec="seconds"),
                source,
                account_scope,
                query_sha256,
            ),
        )


def _clear_retry_deadline(
    db_path: str | Path | None,
    *,
    source: str,
    account_scope: str,
    query_sha256: str,
) -> None:
    with connect(db_path) as connection:
        connection.execute(
            """
            UPDATE wb_collection_cursors
            SET retry_not_before_at = NULL
            WHERE source = ? AND account_scope = ? AND query_sha256 = ?
            """,
            (source, account_scope, query_sha256),
        )


def _retry_delay_seconds(error: WildberriesAPIError, retry_index: int) -> float | None:
    """Return bounded retry backoff for 429/5xx only; token pacing is applied separately."""
    status_code = error.status_code
    if status_code != 429 and not (
        status_code is not None and 500 <= status_code <= 599
    ):
        return None
    backoff = min(2**retry_index, MAX_RETRY_BACKOFF_SECONDS)
    return max(backoff, error.retry_after_seconds or 0.0)


def _save_state(
    db_path: str | Path | None,
    *,
    source: str,
    account_scope: str,
    query_sha256: str,
    cursor: dict[str, Any] | None,
    status: str,
    page_count: int,
    record_count: int,
    last_page_sha256: str | None,
    last_fetched_at: str | None,
    last_request_at: str | None,
    last_error: str | None = None,
) -> None:
    if status not in COLLECTION_STATUSES:
        raise ValueError(f"Unsupported collection state: {status!r}")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with connect(db_path) as connection:
        connection.execute(
            """
            UPDATE wb_collection_cursors
            SET cursor_json = ?, status = ?, page_count = ?, record_count = ?,
                last_page_sha256 = ?, last_fetched_at = ?, last_request_at = ?,
                last_error = ?, updated_at = ?
            WHERE source = ? AND account_scope = ? AND query_sha256 = ?
            """,
            (
                _canonical_json(cursor) if cursor is not None else None,
                status,
                page_count,
                record_count,
                last_page_sha256,
                last_fetched_at,
                last_request_at,
                last_error,
                now,
                source,
                account_scope,
                query_sha256,
            ),
        )


def _stage_page(
    payload: dict[str, Any],
    *,
    db_path: str | Path | None,
    account_scope: str,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="wbops-page-") as directory:
        path = Path(directory) / "page.json"
        path.write_text(_canonical_json(payload), encoding="utf-8")
        return stage_wb_export(path, db_path, account_scope=account_scope)


def collect_wildberries_pages(
    client: WildberriesClient,
    *,
    source: str,
    account_scope: str,
    token_type: str,
    db_path: str | Path | None = None,
    max_pages: int = 10,
    restart: bool = False,
    date_from: str | None = None,
    flag: int = 0,
    start: str | None = None,
    end: str | None = None,
    nm_ids: list[int] | None = None,
    limit: int | None = None,
    subject_ids: list[int] | None = None,
    brand_names: list[str] | None = None,
    tag_ids: list[int] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Collect and stage a bounded page walk; persist the next cursor after each page.

    Re-running the same source, account scope and initial query resumes an interrupted
    walk. Use restart=True only to deliberately start the same query from its beginning.
    """
    if source not in COLLECTABLE_SOURCES:
        raise ValueError(f"Unsupported Wildberries collection source: {source!r}")
    if not isinstance(account_scope, str) or not ACCOUNT_SCOPE_RE.fullmatch(account_scope.strip()):
        raise ValueError("wb-collect requires a stable, non-secret --account-scope alias")
    account_scope = account_scope.strip()
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or not 1 <= max_pages <= MAX_COLLECTION_PAGES:
        raise ValueError(f"max_pages must be between 1 and {MAX_COLLECTION_PAGES}")

    interval = rate_limit_interval(source, token_type)
    is_statistics = source in {
        "wildberries_statistics_orders",
        "wildberries_statistics_sales",
    }
    is_order_feed = source == "wildberries_analytics_order_feed"

    if is_statistics:
        if not isinstance(date_from, str) or not date_from.strip():
            raise ValueError("Statistics collection requires --date-from")
        if isinstance(flag, bool) or not isinstance(flag, int) or flag not in (0, 1):
            raise ValueError("flag must be integer 0 or 1")
        params = {"date_from": date_from.strip(), "flag": flag}
        initial_limit = None
    elif is_order_feed:
        if not isinstance(start, str) or not start.strip():
            raise ValueError("Order Feed collection requires --start")
        if not isinstance(end, str) or not end.strip():
            raise ValueError("Order Feed collection requires --end")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
            raise ValueError("Order Feed limit must be between 1 and 10000")
        params = {
            "start": start.strip(),
            "end": end.strip(),
            "nm_ids": nm_ids or [],
            "subject_ids": subject_ids or [],
            "brand_names": brand_names or [],
            "tag_ids": tag_ids or [],
            "limit": limit,
        }
        initial_limit = limit
    else:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250000:
            raise ValueError("Stocks Report limit must be between 1 and 250000")
        params = {"nm_ids": nm_ids or [], "limit": limit}
        initial_limit = limit

    query_sha256, query_json = _query_hash(source, account_scope, params)
    initial_cursor = _initial_cursor(source, params)
    state = _load_or_create_state(
        db_path,
        source=source,
        account_scope=account_scope,
        query_sha256=query_sha256,
        query_json=query_json,
        initial_cursor=initial_cursor,
        restart=restart,
    )
    if state["status"] == "complete":
        return {
            "status": "already_complete",
            "source": source,
            "account_scope": account_scope,
            "page_count": int(state["page_count"]),
            "record_count": int(state["record_count"]),
            "next_cursor": None,
        }
    if state["status"] == "cursor_stalled":
        return {
            "status": "cursor_stalled",
            "source": source,
            "account_scope": account_scope,
            "page_count": int(state["page_count"]),
            "record_count": int(state["record_count"]),
            "next_cursor": state["cursor"],
            "reason": state.get("last_error"),
        }

    cursor = state["cursor"] or initial_cursor
    total_pages = int(state["page_count"])
    total_records = int(state["record_count"])
    last_page_sha256 = state["last_page_sha256"]
    last_fetched_at = state["last_fetched_at"]
    last_request_at = state.get("last_request_at")
    retry_not_before_at = state.get("retry_not_before_at")
    pages_this_run = 0
    status = "in_progress"

    def fetch_page_with_retry(fetch_page: Callable[[], Any]) -> tuple[Any, str]:
        nonlocal last_request_at, retry_not_before_at
        for retry_index in range(MAX_REQUEST_ATTEMPTS):
            request_started_at = _wait_until_allowed(
                last_request_at,
                interval,
                retry_not_before_at=retry_not_before_at,
                now_fn=now_fn,
                sleep_fn=sleep_fn,
            ).isoformat(timespec="seconds")
            _record_request_start(
                db_path,
                source=source,
                account_scope=account_scope,
                query_sha256=query_sha256,
                requested_at=request_started_at,
            )
            last_request_at = request_started_at
            try:
                page_result = fetch_page()
            except WildberriesAPIError as error:
                delay = _retry_delay_seconds(error, retry_index)
                if delay is None:
                    raise
                retry_now = now_fn()
                if retry_now.tzinfo is None or retry_now.utcoffset() is None:
                    raise ValueError("now_fn must return a timezone-aware datetime") from error
                retry_not_before_at = (
                    retry_now.astimezone(UTC) + timedelta(seconds=delay)
                ).isoformat(timespec="microseconds")
                _record_retry_deadline(
                    db_path,
                    source=source,
                    account_scope=account_scope,
                    query_sha256=query_sha256,
                    retry_not_before_at=retry_not_before_at,
                )
                if retry_index + 1 >= MAX_REQUEST_ATTEMPTS:
                    raise
                sleep_fn(delay)
                continue

            completed_at = now_fn()
            if completed_at.tzinfo is None or completed_at.utcoffset() is None:
                raise ValueError("now_fn must return a timezone-aware datetime")
            _clear_retry_deadline(
                db_path,
                source=source,
                account_scope=account_scope,
                query_sha256=query_sha256,
            )
            retry_not_before_at = None
            return page_result, completed_at.astimezone(UTC).isoformat(timespec="seconds")

        raise RuntimeError("Wildberries request retry loop ended unexpectedly")

    while pages_this_run < max_pages:
        try:
            if source == "wildberries_statistics_orders":
                page, fetched_at = fetch_page_with_retry(
                    lambda date_from=cursor["date_from"]: client.fetch_orders_page(date_from, flag=flag)
                )
                items = page.items
                next_cursor = (
                    {"date_from": page.next_date_from, "flag": flag}
                    if page.next_date_from else None
                )
                request = {"dateFrom": cursor["date_from"], "flag": flag}
                export = {
                    "source": source,
                    "fetched_at": fetched_at,
                    "request": request,
                    "row_count": len(items),
                    "next_date_from": page.next_date_from,
                    "items": items,
                    "note": "Preliminary operational data; do not use as final accounting totals.",
                }
            elif source == "wildberries_statistics_sales":
                page, fetched_at = fetch_page_with_retry(
                    lambda date_from=cursor["date_from"]: client.fetch_sales_page(date_from, flag=flag)
                )
                items = page.items
                next_cursor = (
                    {"date_from": page.next_date_from, "flag": flag}
                    if page.next_date_from else None
                )
                request = {"dateFrom": cursor["date_from"], "flag": flag}
                export = {
                    "source": source,
                    "fetched_at": fetched_at,
                    "request": request,
                    "row_count": len(items),
                    "next_date_from": page.next_date_from,
                    "items": items,
                    "note": "Preliminary operational data; use itemized realization reports for finance.",
                }
            elif is_order_feed:
                page_fetch = partial(
                    client.fetch_order_feed_page,
                    params["start"],
                    params["end"],
                    offset=int(cursor["offset"]),
                    limit=int(initial_limit),
                    snapshot_time=cursor.get("snapshot_time"),
                    nm_ids=params["nm_ids"],
                    subject_ids=params["subject_ids"],
                    brand_names=params["brand_names"],
                    tag_ids=params["tag_ids"],
                )
                page, fetched_at = fetch_page_with_retry(page_fetch)
                if cursor["offset"] > 0 and page.snapshot_time != cursor.get("snapshot_time"):
                    raise WildberriesAPIError(
                        200,
                        "/api/analytics/v1/order-feed",
                        "response snapshotTime changed during an active page walk",
                    )
                items = page.items
                next_cursor = (
                    {"offset": page.next_offset, "snapshot_time": page.snapshot_time}
                    if page.next_offset is not None else None
                )
                export = {
                    "source": source,
                    "fetched_at": fetched_at,
                    "request": page.request,
                    "row_count": len(items),
                    "snapshot_time": page.snapshot_time,
                    "currency": page.currency,
                    "next_offset": page.next_offset,
                    "items": items,
                    "note": "Snapshot-consistent raw Order Feed page; no canonical mapping is performed.",
                }
            else:
                stock_method = (
                    client.fetch_seller_stocks_page
                    if source == "wildberries_analytics_seller_warehouses"
                    else client.fetch_wb_stocks_page
                )
                page, fetched_at = fetch_page_with_retry(
                    lambda fetch=stock_method, page_offset=int(cursor["offset"]): fetch(
                        nm_ids=params["nm_ids"],
                        limit=int(initial_limit),
                        offset=page_offset,
                    )
                )
                items = page.items
                next_cursor = {"offset": page.next_offset} if page.next_offset is not None else None
                request = {
                    "nmIds": params["nm_ids"],
                    "chrtIds": [],
                    "limit": int(initial_limit),
                    "offset": int(cursor["offset"]),
                }
                export = {
                    "source": source,
                    "fetched_at": fetched_at,
                    "request": request,
                    "row_count": len(items),
                    "next_offset": page.next_offset,
                    "items": items,
                    "note": "Current-day source stock metrics are retained without physical on-hand conversion.",
                }

            staged = _stage_page(
                export, db_path=db_path, account_scope=account_scope
            )
            _record_collection_page(
                db_path,
                source=source,
                account_scope=account_scope,
                query_sha256=query_sha256,
                page_sha256=staged["page_sha256"],
                row_count=len(items),
                fetched_at=fetched_at,
                cursor_before=cursor,
                cursor_after=next_cursor,
            )
            total_pages, total_records = _collection_counts(
                db_path,
                source=source,
                account_scope=account_scope,
                query_sha256=query_sha256,
            )
            pages_this_run += 1
            last_page_sha256 = staged["page_sha256"]
            last_fetched_at = fetched_at

            if next_cursor is not None:
                if not _cursor_advances(source, cursor, next_cursor):
                    status = "cursor_stalled"
                    _save_state(
                        db_path,
                        source=source,
                        account_scope=account_scope,
                        query_sha256=query_sha256,
                        cursor=cursor,
                        status=status,
                        page_count=total_pages,
                        record_count=total_records,
                        last_page_sha256=last_page_sha256,
                        last_fetched_at=last_fetched_at,
                        last_request_at=last_request_at,
                        last_error="Provider returned a cursor that did not advance; no retry was attempted.",
                    )
                    break
                cursor = next_cursor
            else:
                cursor = None
                status = "complete"

            _save_state(
                db_path,
                source=source,
                account_scope=account_scope,
                query_sha256=query_sha256,
                cursor=cursor,
                status=status,
                page_count=total_pages,
                record_count=total_records,
                last_page_sha256=last_page_sha256,
                last_fetched_at=last_fetched_at,
                last_request_at=last_request_at,
            )

            if status == "complete":
                break
        except Exception as exc:
            _save_state(
                db_path,
                source=source,
                account_scope=account_scope,
                query_sha256=query_sha256,
                cursor=cursor,
                status="paused",
                page_count=total_pages,
                record_count=total_records,
                last_page_sha256=last_page_sha256,
                last_fetched_at=last_fetched_at,
                last_request_at=last_request_at,
                last_error=(
                    str(exc)[:240]
                    if isinstance(exc, WildberriesAPIError)
                    else type(exc).__name__
                ),
            )
            raise

    if status != "complete" and status != "cursor_stalled":
        status = "limit_reached" if cursor is not None else "complete"
        _save_state(
            db_path,
            source=source,
            account_scope=account_scope,
            query_sha256=query_sha256,
            cursor=cursor,
            status=status,
            page_count=total_pages,
            record_count=total_records,
            last_page_sha256=last_page_sha256,
            last_fetched_at=last_fetched_at,
            last_request_at=last_request_at,
        )

    return {
        "status": status,
        "source": source,
        "account_scope": account_scope,
        "pages_fetched_this_run": pages_this_run,
        "page_count": total_pages,
        "record_count": total_records,
        "last_page_sha256": last_page_sha256,
        "last_fetched_at": last_fetched_at,
        "next_cursor": cursor,
        "rate_limit_interval_seconds": interval,
    }


DEFAULT_STALE_AFTER_SECONDS = 24 * 60 * 60
RUNNING_STALE_AFTER_SECONDS = 15 * 60


def _parse_aware_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _latest_run_health(
    row: Any,
    *,
    now: datetime,
    stale_after_seconds: int,
    running_stale_after_seconds: int,
) -> dict[str, Any]:
    last_fetched_at = row["last_fetched_at"]
    fetched_at = _parse_aware_timestamp(last_fetched_at)
    updated_at = _parse_aware_timestamp(row["updated_at"])
    age_seconds = (
        max(0, int((now - fetched_at).total_seconds()))
        if fetched_at is not None and fetched_at <= now
        else None
    )
    freshness = (
        "unknown"
        if fetched_at is None or fetched_at > now
        else "stale"
        if age_seconds is not None and age_seconds > stale_after_seconds
        else "fresh"
    )
    status = row["status"]
    warning_codes: list[str] = []
    health_status = "unknown"

    if status == "limit_reached":
        health_status = "partial"
        warning_codes.append("page_budget_reached")
    elif status == "paused":
        health_status = "paused"
        warning_codes.append("collection_paused")
    elif status == "cursor_stalled":
        health_status = "stalled"
        warning_codes.append("cursor_stalled")
    elif status == "in_progress":
        updated_age = (
            max(0, int((now - updated_at).total_seconds()))
            if updated_at is not None and updated_at <= now
            else 0
        )
        if updated_age > running_stale_after_seconds:
            health_status = "interrupted"
            warning_codes.append("collection_may_be_interrupted")
        else:
            health_status = "in_progress"
            warning_codes.append("collection_in_progress")
    elif status == "complete":
        if freshness == "stale":
            health_status = "stale"
            warning_codes.append("stale_data")
        elif freshness == "fresh":
            health_status = "healthy"
        else:
            health_status = "unknown"
            warning_codes.append("no_successful_fetch_timestamp")

    if freshness == "stale" and "stale_data" not in warning_codes:
        warning_codes.append("stale_data")
    if fetched_at is not None and fetched_at > now:
        warning_codes.append("fetch_timestamp_in_future")

    return {
        "source": row["source"],
        "status": status,
        "health_status": health_status,
        "freshness_status": freshness,
        "last_fetched_at": last_fetched_at,
        "run_updated_at": row["updated_at"],
        "age_seconds": age_seconds,
        "freshness_threshold_seconds": stale_after_seconds,
        "page_count": int(row["page_count"]),
        "record_count": int(row["record_count"]),
        "has_more_pages": bool(row["cursor_json"]),
        "warning_codes": warning_codes,
    }


def get_collection_summary(
    db_path: str | Path | None = None,
    *,
    now: datetime | None = None,
    stale_after_seconds: int = DEFAULT_STALE_AFTER_SECONDS,
    running_stale_after_seconds: int = RUNNING_STALE_AFTER_SECONDS,
) -> dict[str, Any]:
    """Return aggregate collection status and freshness, without query/account identifiers.

    The 24-hour freshness threshold is an operational warning heuristic, not a
    Wildberries SLA. A bounded page walk is healthy only when its exact query
    completed; limit-reached and paused runs remain visibly partial.
    """
    if (
        isinstance(stale_after_seconds, bool)
        or not isinstance(stale_after_seconds, int)
        or stale_after_seconds <= 0
    ):
        raise ValueError("stale_after_seconds must be a positive integer")
    if (
        isinstance(running_stale_after_seconds, bool)
        or not isinstance(running_stale_after_seconds, int)
        or running_stale_after_seconds <= 0
    ):
        raise ValueError("running_stale_after_seconds must be a positive integer")
    current = now or datetime.now(UTC)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(UTC)

    _create_schema(db_path)
    with connect(db_path) as connection:
        totals = connection.execute(
            "SELECT COUNT(*) AS run_count FROM wb_collection_cursors"
        ).fetchone()
        rows = connection.execute(
            """
            SELECT c.source, c.status,
                   COUNT(DISTINCT c.query_sha256) AS run_count,
                   COUNT(p.page_sha256) AS page_count,
                   COALESCE(SUM(p.row_count), 0) AS record_count,
                   MAX(p.fetched_at) AS last_fetched_at
            FROM wb_collection_cursors c
            LEFT JOIN wb_collection_pages p
              ON p.source = c.source
             AND p.account_scope = c.account_scope
             AND p.query_sha256 = c.query_sha256
            GROUP BY c.source, c.status
            ORDER BY c.source, c.status
            """
        ).fetchall()
        latest_rows = connection.execute(
            """
            SELECT c.source, c.status, c.cursor_json, c.updated_at,
                   COALESCE(p.page_count, 0) AS page_count,
                   COALESCE(p.record_count, 0) AS record_count,
                   p.last_fetched_at
            FROM wb_collection_cursors c
            LEFT JOIN (
                SELECT source, account_scope, query_sha256,
                       COUNT(*) AS page_count,
                       COALESCE(SUM(row_count), 0) AS record_count,
                       MAX(fetched_at) AS last_fetched_at
                FROM wb_collection_pages
                GROUP BY source, account_scope, query_sha256
            ) p
              ON p.source = c.source
             AND p.account_scope = c.account_scope
             AND p.query_sha256 = c.query_sha256
            ORDER BY c.source, c.updated_at DESC, c.created_at DESC,
                     c.query_sha256 DESC, c.account_scope DESC
            """
        ).fetchall()

    latest_by_source: list[dict[str, Any]] = []
    seen_sources: set[str] = set()
    for row in latest_rows:
        if row["source"] in seen_sources:
            continue
        seen_sources.add(row["source"])
        latest_by_source.append(
            _latest_run_health(
                row,
                now=current,
                stale_after_seconds=stale_after_seconds,
                running_stale_after_seconds=running_stale_after_seconds,
            )
        )

    warning_count = sum(bool(item["warning_codes"]) for item in latest_by_source)
    return {
        "run_count": int(totals["run_count"]),
        "warning_count": warning_count,
        "freshness_policy": {
            "stale_after_seconds": stale_after_seconds,
            "running_stale_after_seconds": running_stale_after_seconds,
            "description": (
                "Operational heuristic only; not a Wildberries refresh SLA. "
                "Freshness is based on the last successfully staged page."
            ),
        },
        "by_source": [
            {
                "source": row["source"],
                "status": row["status"],
                "run_count": int(row["run_count"]),
                "page_count": int(row["page_count"]),
                "record_count": int(row["record_count"]),
                "last_fetched_at": row["last_fetched_at"],
            }
            for row in rows
        ],
        "latest_by_source": latest_by_source,
    }
