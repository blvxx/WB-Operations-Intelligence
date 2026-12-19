"""Safe, idempotent staging of raw Wildberries API export pages."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from wbops.db import connect, init_db
from wbops.order_feed_staging import (
    create_order_feed_landing_schema,
    get_order_feed_landing_summary,
    persist_order_feed_landing,
    prepare_order_feed_landing,
)
from wbops.source_landing import (
    TYPED_SOURCE_LANDING_SOURCES,
    create_source_landing_schema,
    get_source_landing_summaries,
    persist_source_landing,
    prepare_source_landing,
)

ALLOWED_SOURCES = {
    "wildberries_statistics_orders",
    "wildberries_statistics_sales",
    "wildberries_analytics_wb_warehouses",
    "wildberries_analytics_seller_warehouses",
    "wildberries_analytics_order_feed",
}
MAX_EXPORT_BYTES = 100 * 1024 * 1024
MAX_EXPORT_ROWS = 250_000
SENSITIVE_NORMALIZED_KEYS = {
    "authorization", "proxyauthorization", "cookie", "setcookie", "token",
    "apitoken", "wbapitoken", "accesstoken", "refreshtoken", "apikey",
    "xapikey", "secret", "clientsecret", "password", "bearer",
}


def _normalise_key(value: Any) -> str:
    return "".join(character for character in str(value).lower() if character.isalnum())


def _is_sensitive_key(value: Any) -> bool:
    key = _normalise_key(value)
    return (
        key in SENSITIVE_NORMALIZED_KEYS
        or key.endswith(("token", "apikey", "secret", "password", "authorization", "cookie"))
    )


def _reject_credentials(value: Any, path: str = "payload") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if _is_sensitive_key(key):
                raise ValueError(f"{path}: sensitive field {key!r} must not be staged")
            _reject_credentials(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_credentials(child, f"{path}[{index}]")


def _reject_non_finite_json_constant(value: str) -> None:
    raise ValueError(f"Non-standard JSON numeric constant {value!r} is not allowed")


def stage_wb_export(
    input_file: str | Path,
    db_path: str | Path | None = None,
    *,
    account_scope: str | None = None,
) -> dict[str, Any]:
    """Store one CLI JSON export as an immutable, checksum-addressed staging page.

    The checksum covers the stable page identity (source, request and item records),
    not fetched_at or display notes. Order Feed identity also includes response
    snapshot_time and currency because they define the page-walk snapshot and the
    monetary context. A later retrieval of the same provider page is therefore
    idempotent while its original payload and first-seen timestamp remain preserved
    in SQLite.
    """
    source_path = Path(input_file)
    if not source_path.is_file():
        raise FileNotFoundError(f"Wildberries export file does not exist: {source_path}")
    if source_path.stat().st_size > MAX_EXPORT_BYTES:
        raise ValueError(
            f"Wildberries export exceeds the {MAX_EXPORT_BYTES // (1024 * 1024)} MiB size limit"
        )

    try:
        payload = json.loads(
            source_path.read_text(encoding="utf-8"),
            parse_constant=_reject_non_finite_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Wildberries export must be valid UTF-8 JSON with finite numbers") from exc

    if not isinstance(payload, dict):
        raise ValueError("Wildberries export must contain a JSON object")

    source = payload.get("source")
    if not isinstance(source, str) or source not in ALLOWED_SOURCES:
        raise ValueError(f"Unsupported Wildberries source: {source!r}")

    fetched_at = payload.get("fetched_at")
    if not isinstance(fetched_at, str) or not fetched_at.strip():
        raise ValueError("Wildberries export is missing fetched_at")
    try:
        parsed_fetched_at = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("fetched_at must be an ISO-8601 datetime") from exc
    if parsed_fetched_at.tzinfo is None or parsed_fetched_at.utcoffset() is None:
        raise ValueError("fetched_at must include a timezone offset")

    request = payload.get("request")
    items = payload.get("items")
    if not isinstance(request, dict):
        raise ValueError("Wildberries export request must be a JSON object")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError("Wildberries export items must be an array of JSON objects")
    if len(items) > MAX_EXPORT_ROWS:
        raise ValueError(f"Wildberries export cannot contain more than {MAX_EXPORT_ROWS} rows")

    row_count = payload.get("row_count", len(items))
    if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count != len(items):
        raise ValueError("row_count must equal the number of items")

    _reject_credentials(payload)
    canonical_payload = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    identity: dict[str, Any] = {"source": source, "request": request, "items": items}
    if source == "wildberries_analytics_order_feed":
        snapshot_time = payload.get("snapshot_time")
        if not isinstance(snapshot_time, str) or not snapshot_time.strip():
            raise ValueError("Order Feed export is missing snapshot_time")
        snapshot_time = snapshot_time.strip()
        try:
            parsed_snapshot_time = datetime.fromisoformat(
                snapshot_time.replace("Z", "+00:00")
            )
        except ValueError as exc:
            raise ValueError("snapshot_time must be an ISO-8601 datetime") from exc
        if parsed_snapshot_time.tzinfo is None or parsed_snapshot_time.utcoffset() is None:
            raise ValueError("snapshot_time must include a timezone offset")

        currency = payload.get("currency")
        if not isinstance(currency, str) or not currency.strip():
            raise ValueError("Order Feed export currency must be a non-empty string")
        identity["response_metadata"] = {
            "snapshot_time": snapshot_time,
            "currency": currency.strip(),
        }

    prepared_order_feed = (
        prepare_order_feed_landing(payload, account_scope)
        if source == "wildberries_analytics_order_feed"
        else None
    )
    prepared_source_landing = (
        prepare_source_landing(payload, account_scope)
        if source in TYPED_SOURCE_LANDING_SOURCES and account_scope is not None
        else None
    )
    stable_identity = json.dumps(
        identity,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    payload_sha256 = hashlib.sha256(stable_identity.encode("utf-8")).hexdigest()
    # Store comparable UTC timestamps so MAX(fetched_at) is chronologically correct
    # even when source files were fetched with different local offsets.
    fetched_at_utc = parsed_fetched_at.astimezone(UTC).isoformat(timespec="seconds")
    imported_at = datetime.now(UTC).isoformat(timespec="seconds")
    init_db(db_path)

    order_feed_landing = None
    with connect(db_path) as connection:
        if prepared_order_feed is not None:
            create_order_feed_landing_schema(connection)
        if prepared_source_landing is not None:
            create_source_landing_schema(connection)
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO api_staging_pages
                (page_sha256, source, fetched_at, imported_at, row_count, request_json, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload_sha256,
                source,
                fetched_at_utc,
                imported_at,
                row_count,
                json.dumps(request, ensure_ascii=False, sort_keys=True),
                canonical_payload,
            ),
        )
        inserted = cursor.rowcount == 1
        if prepared_order_feed is not None:
            order_feed_landing = persist_order_feed_landing(
                connection,
                prepared=prepared_order_feed,
                page_sha256=payload_sha256,
                fetched_at=fetched_at_utc,
            )
        source_landing = None
        if prepared_source_landing is not None:
            source_landing = persist_source_landing(
                connection,
                prepared=prepared_source_landing,
                page_sha256=payload_sha256,
                fetched_at=fetched_at_utc,
            )

    result = {
        "status": "staged" if inserted else "already_staged",
        "source": source,
        "row_count": row_count,
        "page_sha256": payload_sha256,
        "fetched_at": fetched_at_utc,
    }
    if order_feed_landing is not None:
        result["order_feed_landing"] = order_feed_landing
    if source_landing is not None:
        result["typed_source_landing"] = source_landing
    return result


def get_staging_summary(db_path: str | Path | None = None) -> dict[str, Any]:
    """Return aggregate staging metadata without exposing raw seller records."""
    init_db(db_path)
    with connect(db_path) as connection:
        totals = connection.execute(
            """
            SELECT COUNT(*) AS page_count,
                   COALESCE(SUM(row_count), 0) AS record_count,
                   MAX(fetched_at) AS last_fetched_at
            FROM api_staging_pages
            """
        ).fetchone()
        rows = connection.execute(
            """
            SELECT source, COUNT(*) AS page_count,
                   COALESCE(SUM(row_count), 0) AS record_count,
                   MAX(fetched_at) AS last_fetched_at
            FROM api_staging_pages
            GROUP BY source
            ORDER BY source
            """
        ).fetchall()
        order_feed_landing = get_order_feed_landing_summary(connection)
        typed_source_landings = get_source_landing_summaries(connection)

    return {
        "page_count": int(totals["page_count"]),
        "record_count": int(totals["record_count"]),
        "last_fetched_at": totals["last_fetched_at"],
        "by_source": [
            {
                "source": row["source"],
                "page_count": int(row["page_count"]),
                "record_count": int(row["record_count"]),
                "last_fetched_at": row["last_fetched_at"],
            }
            for row in rows
        ],
        "order_feed_landing": order_feed_landing,
        "typed_source_landings": typed_source_landings,
    }



def list_staged_pages(
    db_path: str | Path | None = None,
    *,
    source: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """List staging metadata only; never return raw provider item payloads."""
    if source is not None and (not isinstance(source, str) or source not in ALLOWED_SOURCES):
        raise ValueError(f"Unsupported Wildberries source filter: {source!r}")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be an integer between 1 and 500")

    init_db(db_path)
    query = """
        SELECT page_sha256, source, fetched_at, imported_at,
               row_count, request_json
        FROM api_staging_pages
    """
    parameters: list[Any] = []
    if source is not None:
        query += " WHERE source = ?"
        parameters.append(source)
    query += " ORDER BY fetched_at DESC, imported_at DESC, page_sha256 ASC LIMIT ?"
    parameters.append(limit)

    with connect(db_path) as connection:
        rows = connection.execute(query, parameters).fetchall()

    pages = []
    for row in rows:
        request = json.loads(row["request_json"])
        if not isinstance(request, dict):
            raise ValueError("Stored staging request metadata is invalid")
        pages.append({
            "page_sha256": row["page_sha256"],
            "source": row["source"],
            "fetched_at": row["fetched_at"],
            "imported_at": row["imported_at"],
            "row_count": int(row["row_count"]),
            "request": request,
        })

    return {
        "source_filter": source,
        "limit": limit,
        "page_count": len(pages),
        "pages": pages,
    }
