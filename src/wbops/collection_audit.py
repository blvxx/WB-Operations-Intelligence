"""Read-only integrity audit for paginated Wildberries collection journals."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from wbops.collection import COLLECTABLE_SOURCES, _create_schema
from wbops.db import connect

_INVALID = object()
STATISTICS_SOURCES = {
    "wildberries_statistics_orders",
    "wildberries_statistics_sales",
}
ORDER_FEED_SOURCE = "wildberries_analytics_order_feed"


def _decode_json(value: Any) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return _INVALID


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _utc_timestamp(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC).isoformat(timespec="seconds")


def _initial_cursor(source: str, query: Any) -> dict[str, Any] | None:
    if not isinstance(query, dict):
        return None
    parameters = query.get("parameters")
    if not isinstance(parameters, dict):
        return None
    if source in STATISTICS_SOURCES:
        date_from = parameters.get("date_from")
        flag = parameters.get("flag")
        if (
            not isinstance(date_from, str)
            or isinstance(flag, bool)
            or not isinstance(flag, int)
        ):
            return None
        return {"date_from": date_from, "flag": flag}
    if source == ORDER_FEED_SOURCE:
        return {"offset": 0, "snapshot_time": None}
    return {"offset": 0}


def _expected_after(
    source: str,
    payload: dict[str, Any],
    parameters: dict[str, Any],
) -> dict[str, Any] | None | object:
    if source in STATISTICS_SOURCES:
        next_date = payload.get("next_date_from")
        if not next_date:
            return None
        if not isinstance(next_date, str):
            return _INVALID
        return {"date_from": next_date, "flag": parameters.get("flag")}
    if source == ORDER_FEED_SOURCE:
        next_offset = payload.get("next_offset")
        if next_offset is None:
            return None
        snapshot_time = payload.get("snapshot_time")
        if (
            isinstance(next_offset, bool)
            or not isinstance(next_offset, int)
            or next_offset < 0
            or not isinstance(snapshot_time, str)
            or not snapshot_time
        ):
            return _INVALID
        return {"offset": next_offset, "snapshot_time": snapshot_time}
    next_offset = payload.get("next_offset")
    if next_offset is None:
        return None
    if isinstance(next_offset, bool) or not isinstance(next_offset, int):
        return _INVALID
    return {"offset": next_offset}


def _request_matches_cursor(
    source: str,
    request: dict[str, Any],
    cursor: dict[str, Any],
) -> bool:
    if source in STATISTICS_SOURCES:
        return (
            request.get("dateFrom") == cursor.get("date_from")
            and request.get("flag") == cursor.get("flag")
        )
    if source == ORDER_FEED_SOURCE:
        pagination = request.get("pagination")
        offset = cursor.get("offset")
        if (
            not isinstance(pagination, dict)
            or isinstance(offset, bool)
            or not isinstance(offset, int)
        ):
            return False
        if pagination.get("offset") != offset:
            return False
        if offset > 0:
            return pagination.get("snapshotTime") == cursor.get("snapshot_time")
        return True
    return request.get("offset") == cursor.get("offset")


def _page_identity_hash(source: str, payload: dict[str, Any]) -> str | None:
    request = payload.get("request")
    items = payload.get("items")
    if (
        payload.get("source") != source
        or not isinstance(request, dict)
        or not isinstance(items, list)
        or any(not isinstance(item, dict) for item in items)
    ):
        return None
    identity: dict[str, Any] = {
        "source": source,
        "request": request,
        "items": items,
    }
    if source == ORDER_FEED_SOURCE:
        snapshot_time = payload.get("snapshot_time")
        currency = payload.get("currency")
        if not isinstance(snapshot_time, str) or not isinstance(currency, str):
            return None
        identity["response_metadata"] = {
            "snapshot_time": snapshot_time.strip(),
            "currency": currency.strip(),
        }
    try:
        encoded = _canonical_json(identity).encode("utf-8")
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded).hexdigest()


def audit_collection_integrity(
    db_path: str | Path | None = None,
    *,
    source: str | None = None,
) -> dict[str, Any]:
    """Compare collection cursors and page journals with immutable raw staging.

    This audit is read-only. It verifies locally stored metadata, page payload
    checksums, cursor continuity and persisted counters. It does not infer a
    marketplace-wide expected row/page total where the provider exposes none.
    """
    if source is not None and source not in COLLECTABLE_SOURCES:
        raise ValueError(f"Unsupported Wildberries collection source: {source!r}")

    _create_schema(db_path)
    with connect(db_path) as connection:
        query_sql = """
            SELECT source, account_scope, query_sha256, query_json, cursor_json,
                   status, page_count, record_count, last_page_sha256,
                   last_fetched_at
            FROM wb_collection_cursors
        """
        query_parameters: tuple[Any, ...] = ()
        if source is not None:
            query_sql += " WHERE source = ?"
            query_parameters = (source,)
        query_sql += " ORDER BY source, created_at, query_sha256"
        query_rows = connection.execute(
            query_sql, query_parameters
        ).fetchall()

        run_results: list[dict[str, Any]] = []
        source_totals: dict[str, dict[str, Any]] = {}
        source_issue_counts: dict[str, Counter[str]] = defaultdict(Counter)
        global_issues: Counter[str] = Counter()
        checked_page_count = 0
        checked_record_count = 0
        incomplete_run_count = 0

        for cursor_row in query_rows:
            run_source = cursor_row["source"]
            issue_counts: Counter[str] = Counter()

            def add_issue(
                code: str, count: int = 1, counter: Counter[str] = issue_counts
            ) -> None:
                counter[code] += count

            query = _decode_json(cursor_row["query_json"])
            parameters: dict[str, Any] = {}
            expected_initial = None
            if not isinstance(query, dict):
                add_issue("query_metadata_invalid")
            else:
                if (
                    query.get("source") != run_source
                    or query.get("account_scope") != cursor_row["account_scope"]
                    or not isinstance(query.get("parameters"), dict)
                ):
                    add_issue("query_metadata_mismatch")
                else:
                    parameters = query["parameters"]
                    expected_initial = _initial_cursor(run_source, query)

            stored_query_json = cursor_row["query_json"]
            expected_query_hash = hashlib.sha256(
                stored_query_json.encode("utf-8")
            ).hexdigest()
            if expected_query_hash != cursor_row["query_sha256"]:
                add_issue("query_hash_mismatch")

            page_sql = """
                SELECT p.rowid AS journal_position,
                       p.page_sha256,
                       p.row_count AS journal_row_count,
                       p.fetched_at AS journal_fetched_at,
                       p.cursor_before_json,
                       p.cursor_after_json,
                       s.page_sha256 AS staged_page_sha256,
                       s.source AS staged_source,
                       s.row_count AS staged_row_count,
                       s.fetched_at AS staged_fetched_at,
                       s.request_json AS staged_request_json,
                       s.payload_json
                FROM wb_collection_pages p
                LEFT JOIN api_staging_pages s
                  ON s.page_sha256 = p.page_sha256
                WHERE p.source = ?
                  AND p.account_scope = ?
                  AND p.query_sha256 = ?
                ORDER BY p.rowid
            """
            page_rows = connection.execute(
                page_sql,
                (
                    run_source,
                    cursor_row["account_scope"],
                    cursor_row["query_sha256"],
                ),
            )

            journal_page_count = 0
            journal_record_count = 0
            parsed_pages: list[dict[str, Any]] = []

            for page in page_rows:
                journal_page_count += 1
                journal_record_count += int(page["journal_row_count"])
                before = _decode_json(page["cursor_before_json"])
                after = _decode_json(page["cursor_after_json"])
                if not isinstance(before, dict):
                    add_issue("page_cursor_before_invalid")
                    before = _INVALID
                if after is not None and not isinstance(after, dict):
                    add_issue("page_cursor_after_invalid")
                    after = _INVALID

                parsed_pages.append(
                    {
                        "page_sha256": page["page_sha256"],
                        "fetched_at": page["journal_fetched_at"],
                        "before": before,
                        "after": after,
                    }
                )

                if page["staged_page_sha256"] is None:
                    add_issue("raw_page_missing")
                    continue
                if page["staged_source"] != run_source:
                    add_issue("raw_page_source_mismatch")
                if int(page["staged_row_count"]) != int(page["journal_row_count"]):
                    add_issue("journal_staged_row_count_mismatch")

                payload = _decode_json(page["payload_json"])
                if not isinstance(payload, dict):
                    add_issue("raw_page_payload_invalid")
                    continue
                if payload.get("source") != run_source:
                    add_issue("payload_source_mismatch")

                items = payload.get("items")
                request = payload.get("request")
                if (
                    not isinstance(items, list)
                    or any(not isinstance(item, dict) for item in items)
                    or not isinstance(request, dict)
                ):
                    add_issue("raw_page_payload_shape_invalid")
                    continue

                payload_row_count = payload.get("row_count")
                if (
                    isinstance(payload_row_count, bool)
                    or not isinstance(payload_row_count, int)
                    or payload_row_count != len(items)
                ):
                    add_issue("payload_row_count_mismatch")
                if payload_row_count != int(page["staged_row_count"]):
                    add_issue("payload_staged_row_count_mismatch")

                staged_request = _decode_json(page["staged_request_json"])
                if not isinstance(staged_request, dict):
                    add_issue("staged_request_invalid")
                elif staged_request != request:
                    add_issue("staged_request_mismatch")

                payload_fetched_at = _utc_timestamp(payload.get("fetched_at"))
                staged_fetched_at = _utc_timestamp(page["staged_fetched_at"])
                journal_fetched_at = _utc_timestamp(page["journal_fetched_at"])
                if (
                    payload_fetched_at is None
                    or staged_fetched_at is None
                    or journal_fetched_at is None
                ):
                    add_issue("page_timestamp_invalid")
                elif not (
                    payload_fetched_at == staged_fetched_at == journal_fetched_at
                ):
                    add_issue("page_timestamp_mismatch")

                calculated_hash = _page_identity_hash(run_source, payload)
                if calculated_hash is None:
                    add_issue("page_checksum_unverifiable")
                elif calculated_hash != page["page_sha256"]:
                    add_issue("raw_page_checksum_mismatch")

                if before is not _INVALID:
                    if not _request_matches_cursor(run_source, request, before):
                        add_issue("request_cursor_mismatch")
                expected_cursor_after = _expected_after(
                    run_source, payload, parameters
                )
                if expected_cursor_after is _INVALID:
                    add_issue("provider_cursor_metadata_invalid")
                elif after is not _INVALID and after != expected_cursor_after:
                    add_issue("provider_cursor_mismatch")

            checked_page_count += journal_page_count
            checked_record_count += journal_record_count
            if int(cursor_row["page_count"]) != journal_page_count:
                add_issue("cursor_page_count_mismatch")
            if int(cursor_row["record_count"]) != journal_record_count:
                add_issue("cursor_record_count_mismatch")

            if parsed_pages:
                if (
                    expected_initial is not None
                    and parsed_pages[0]["before"] is not _INVALID
                    and parsed_pages[0]["before"] != expected_initial
                ):
                    add_issue("cursor_chain_start_mismatch")

                for previous, current in zip(parsed_pages, parsed_pages[1:], strict=False):
                    previous_after = previous["after"]
                    current_before = current["before"]
                    if (
                        previous_after is _INVALID
                        or current_before is _INVALID
                        or previous_after is None
                        or previous_after != current_before
                    ):
                        add_issue("cursor_chain_gap")

            status = cursor_row["status"]
            stored_cursor = _decode_json(cursor_row["cursor_json"])
            if stored_cursor is not None and not isinstance(stored_cursor, dict):
                add_issue("stored_cursor_invalid")
                stored_cursor = _INVALID

            last_page = parsed_pages[-1] if parsed_pages else None
            expected_last_sha = last_page["page_sha256"] if last_page else None
            if cursor_row["last_page_sha256"] != expected_last_sha:
                add_issue("last_page_checksum_pointer_mismatch")
            expected_last_fetched = last_page["fetched_at"] if last_page else None
            if cursor_row["last_fetched_at"] != expected_last_fetched:
                add_issue("last_fetch_timestamp_pointer_mismatch")

            if status == "complete":
                if not parsed_pages:
                    add_issue("completed_without_pages")
                if stored_cursor is not None:
                    add_issue("completed_cursor_not_null")
                if last_page is not None and last_page["after"] is not None:
                    add_issue("completed_with_continuation_cursor")
            elif status == "cursor_stalled":
                if last_page is not None and last_page["before"] is not _INVALID:
                    if stored_cursor != last_page["before"]:
                        add_issue("cursor_checkpoint_mismatch")
            elif last_page is not None:
                last_after = last_page["after"]
                if last_after is not _INVALID and stored_cursor != last_after:
                    add_issue("cursor_checkpoint_mismatch")
            elif expected_initial is not None and stored_cursor != expected_initial:
                add_issue("cursor_checkpoint_mismatch")

            run_issue_count = sum(issue_counts.values())
            global_issues.update(issue_counts)
            source_issue_counts[run_source].update(issue_counts)
            if status != "complete":
                incomplete_run_count += 1

            run_results.append(
                {
                    "source": run_source,
                    "collection_status": status,
                    "page_count": journal_page_count,
                    "record_count": journal_record_count,
                    "issue_count": run_issue_count,
                    "issue_codes": sorted(issue_counts),
                }
            )

            totals = source_totals.setdefault(
                run_source,
                {
                    "source": run_source,
                    "run_count": 0,
                    "incomplete_run_count": 0,
                    "checked_page_count": 0,
                    "checked_record_count": 0,
                    "issue_count": 0,
                    "issue_codes": set(),
                },
            )
            totals["run_count"] += 1
            totals["incomplete_run_count"] += int(status != "complete")
            totals["checked_page_count"] += journal_page_count
            totals["checked_record_count"] += journal_record_count
            totals["issue_count"] += run_issue_count
            totals["issue_codes"].update(issue_counts)

    by_source = []
    for totals in source_totals.values():
        by_source.append(
            {
                **{
                    key: value
                    for key, value in totals.items()
                    if key != "issue_codes"
                },
                "issue_codes": sorted(totals["issue_codes"]),
            }
        )
    by_source.sort(key=lambda item: item["source"])

    issue_rows = [
        {"source": issue_source, "code": code, "count": count}
        for issue_source, counts in sorted(source_issue_counts.items())
        for code, count in sorted(counts.items())
    ]

    return {
        "audit_status": "issues_found" if sum(global_issues.values()) else "clean",
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_filter": source,
        "run_count": len(run_results),
        "incomplete_run_count": incomplete_run_count,
        "checked_page_count": checked_page_count,
        "checked_record_count": checked_record_count,
        "issue_count": sum(global_issues.values()),
        "issue_code_counts": [
            {"code": code, "count": count}
            for code, count in sorted(global_issues.items())
        ],
        "by_source": by_source,
        "runs": run_results,
        "issues": issue_rows,
        "limitations": (
            "Checks local journal, raw-page metadata, payload checksum and cursor continuity. "
            "Does not infer an external expected page/record total or prove that mutable "
            "stock offsets formed one atomic snapshot."
        ),
    }
