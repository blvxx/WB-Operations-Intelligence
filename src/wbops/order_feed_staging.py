"""Typed, source-specific landing for Wildberries Order Feed pages.

This is not canonical order or sales normalization. Provider lifecycle, money and
warehouse semantics remain intact until the canonical mapping gates are reviewed.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from typing import Any

NORMALIZER_VERSION = "1.0.0"
ORDER_FEED_STATUSES = frozenset({"created", "buyout", "cancel", "return", "returnDefective"})
ACCOUNT_SCOPE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

ORDER_FEED_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS wb_order_feed_snapshots (
    page_sha256 TEXT NOT NULL,
    account_scope TEXT NOT NULL,
    snapshot_time TEXT NOT NULL,
    currency TEXT NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    page_offset INTEGER NOT NULL CHECK (page_offset >= 0),
    page_limit INTEGER NOT NULL CHECK (page_limit BETWEEN 1 AND 10000),
    fetched_at TEXT NOT NULL,
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    normalizer_version TEXT NOT NULL,
    PRIMARY KEY (page_sha256, account_scope),
    FOREIGN KEY (page_sha256)
        REFERENCES api_staging_pages(page_sha256) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_wb_order_feed_scope_snapshot
    ON wb_order_feed_snapshots(account_scope, snapshot_time);

CREATE TABLE IF NOT EXISTS wb_order_feed_items (
    page_sha256 TEXT NOT NULL,
    account_scope TEXT NOT NULL,
    row_index INTEGER NOT NULL CHECK (row_index >= 0),
    srid TEXT,
    nm_id TEXT,
    chrt_id TEXT,
    created_at TEXT,
    updated_at TEXT,
    provider_status TEXT,
    cancel_type_json TEXT,
    warehouse_name TEXT,
    warehouse_region TEXT,
    is_mp INTEGER CHECK (is_mp IN (0, 1) OR is_mp IS NULL),
    destination_city TEXT,
    destination_district TEXT,
    seller_price_json TEXT,
    is_b2b INTEGER CHECK (is_b2b IN (0, 1) OR is_b2b IS NULL),
    validation_state TEXT NOT NULL CHECK (validation_state IN ('validated', 'quarantined')),
    validation_errors_json TEXT NOT NULL,
    raw_item_json TEXT NOT NULL,
    PRIMARY KEY (page_sha256, account_scope, row_index),
    FOREIGN KEY (page_sha256, account_scope)
        REFERENCES wb_order_feed_snapshots(page_sha256, account_scope)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_wb_order_feed_items_scope_status
    ON wb_order_feed_items(account_scope, provider_status, updated_at);
"""


def _aware_timestamp(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip()
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return normalized


def _provider_identifier(value: Any, *, numeric: bool = False) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        if value <= 0:
            return None
        result = str(value)
    elif isinstance(value, str) and value.strip():
        result = value.strip()
    else:
        return None
    if numeric and (not result.isascii() or not result.isdecimal() or int(result) <= 0):
        return None
    return result


def _json_text(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _optional_text(item: dict[str, Any], key: str, errors: list[str]) -> str | None:
    value = item.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        errors.append(f"{key}:expected_string")
        return None
    return value


def _optional_bool(item: dict[str, Any], key: str, errors: list[str]) -> int | None:
    value = item.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        errors.append(f"{key}:expected_boolean")
        return None
    return int(value)


def _prepare_item(item: dict[str, Any], row_index: int) -> dict[str, Any]:
    errors: list[str] = []

    srid = _provider_identifier(item.get("srid"))
    nm_id = _provider_identifier(item.get("nmId"), numeric=True)
    chrt_id = _provider_identifier(item.get("chrtId"), numeric=True)
    created_at = _aware_timestamp(item.get("createdAt"))
    updated_at = _aware_timestamp(item.get("updatedAt"))

    for key, value in (
        ("srid", srid),
        ("nmId", nm_id),
        ("chrtId", chrt_id),
        ("createdAt", created_at),
        ("updatedAt", updated_at),
    ):
        if value is None:
            errors.append(f"{key}:missing_or_invalid")

    status_value = item.get("status")
    provider_status = status_value.strip() if isinstance(status_value, str) else None
    if provider_status is None or not provider_status:
        errors.append("status:missing_or_invalid")
    elif provider_status not in ORDER_FEED_STATUSES:
        errors.append("status:unknown_enum")

    cancel_type_json = _json_text(item.get("cancelType"))
    seller_price_json = _json_text(item.get("sellerPrice"))
    seller_price = item.get("sellerPrice")
    if seller_price is not None:
        if (
            isinstance(seller_price, bool)
            or not isinstance(seller_price, (int, float))
            or (isinstance(seller_price, float) and not math.isfinite(seller_price))
            or seller_price < 0
        ):
            errors.append("sellerPrice:expected_non_negative_number")

    warehouse_name = _optional_text(item, "warehouseName", errors)
    warehouse_region = _optional_text(item, "warehouseRegion", errors)
    destination_city = _optional_text(item, "destinationCity", errors)
    destination_district = _optional_text(item, "destinationDistrict", errors)
    is_mp = _optional_bool(item, "isMp", errors)
    is_b2b = _optional_bool(item, "isB2b", errors)

    return {
        "row_index": row_index,
        "srid": srid,
        "nm_id": nm_id,
        "chrt_id": chrt_id,
        "created_at": created_at,
        "updated_at": updated_at,
        "provider_status": provider_status,
        "cancel_type_json": cancel_type_json,
        "warehouse_name": warehouse_name,
        "warehouse_region": warehouse_region,
        "is_mp": is_mp,
        "destination_city": destination_city,
        "destination_district": destination_district,
        "seller_price_json": seller_price_json,
        "is_b2b": is_b2b,
        "validation_state": "validated" if not errors else "quarantined",
        "validation_errors_json": json.dumps(errors, ensure_ascii=False),
        "raw_item_json": _json_text(item),
    }


def prepare_order_feed_landing(
    payload: dict[str, Any], account_scope: str | None
) -> dict[str, Any]:
    """Validate page-level provenance and prepare typed rows without canonical mapping."""
    if not isinstance(account_scope, str) or not ACCOUNT_SCOPE_RE.fullmatch(account_scope.strip()):
        raise ValueError(
            "Order Feed staging requires --account-scope using a non-secret alias "
            "(1-64 letters, digits, dot, underscore or hyphen)"
        )
    scope = account_scope.strip()

    request = payload.get("request")
    selected_period = request.get("selectedPeriod") if isinstance(request, dict) else None
    pagination = request.get("pagination") if isinstance(request, dict) else None
    if not isinstance(selected_period, dict) or not isinstance(pagination, dict):
        raise ValueError("Order Feed request must contain selectedPeriod and pagination objects")

    period_start = _aware_timestamp(selected_period.get("start"))
    period_end = _aware_timestamp(selected_period.get("end"))
    if period_start is None or period_end is None:
        raise ValueError("Order Feed selectedPeriod timestamps must include timezone offsets")
    start_dt = datetime.fromisoformat(period_start.replace("Z", "+00:00"))
    end_dt = datetime.fromisoformat(period_end.replace("Z", "+00:00"))
    if start_dt.utcoffset() != end_dt.utcoffset() or start_dt > end_dt:
        raise ValueError("Order Feed selectedPeriod must be ordered and use the same timezone offset")

    page_offset = pagination.get("offset")
    page_limit = pagination.get("limit")
    if isinstance(page_offset, bool) or not isinstance(page_offset, int) or page_offset < 0:
        raise ValueError("Order Feed pagination.offset must be a non-negative integer")
    if (
        isinstance(page_limit, bool)
        or not isinstance(page_limit, int)
        or not 1 <= page_limit <= 10000
    ):
        raise ValueError("Order Feed pagination.limit must be between 1 and 10000")

    snapshot_time = _aware_timestamp(payload.get("snapshot_time"))
    currency = payload.get("currency")
    if snapshot_time is None or not isinstance(currency, str) or not currency.strip():
        raise ValueError("Order Feed snapshot_time and currency are required")
    if not isinstance(payload.get("items"), list):
        raise ValueError("Order Feed items must be an array")

    rows = [_prepare_item(item, index) for index, item in enumerate(payload["items"])]
    validated_count = sum(row["validation_state"] == "validated" for row in rows)
    return {
        "account_scope": scope,
        "snapshot_time": snapshot_time,
        "currency": currency.strip(),
        "period_start": period_start,
        "period_end": period_end,
        "page_offset": page_offset,
        "page_limit": page_limit,
        "rows": rows,
        "row_count": len(rows),
        "validated_count": validated_count,
        "quarantined_count": len(rows) - validated_count,
        "normalizer_version": NORMALIZER_VERSION,
    }


def create_order_feed_landing_schema(connection: Any) -> None:
    """Create additive landing tables; never alters canonical business tables."""
    connection.executescript(ORDER_FEED_SCHEMA_SQL)


def persist_order_feed_landing(
    connection: Any,
    *,
    prepared: dict[str, Any],
    page_sha256: str,
    fetched_at: str,
) -> dict[str, Any]:
    """Persist one immutable typed projection linked to its raw page checksum."""
    cursor = connection.execute(
        """
        INSERT OR IGNORE INTO wb_order_feed_snapshots (
            page_sha256, account_scope, snapshot_time, currency,
            period_start, period_end, page_offset, page_limit,
            fetched_at, row_count, normalizer_version
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            page_sha256,
            prepared["account_scope"],
            prepared["snapshot_time"],
            prepared["currency"],
            prepared["period_start"],
            prepared["period_end"],
            prepared["page_offset"],
            prepared["page_limit"],
            fetched_at,
            prepared["row_count"],
            prepared["normalizer_version"],
        ),
    )
    inserted = cursor.rowcount == 1

    for row in prepared["rows"]:
        connection.execute(
            """
            INSERT OR IGNORE INTO wb_order_feed_items (
                page_sha256, account_scope, row_index,
                srid, nm_id, chrt_id, created_at, updated_at, provider_status,
                cancel_type_json, warehouse_name, warehouse_region, is_mp,
                destination_city, destination_district, seller_price_json, is_b2b,
                validation_state, validation_errors_json, raw_item_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                page_sha256,
                prepared["account_scope"],
                row["row_index"],
                row["srid"],
                row["nm_id"],
                row["chrt_id"],
                row["created_at"],
                row["updated_at"],
                row["provider_status"],
                row["cancel_type_json"],
                row["warehouse_name"],
                row["warehouse_region"],
                row["is_mp"],
                row["destination_city"],
                row["destination_district"],
                row["seller_price_json"],
                row["is_b2b"],
                row["validation_state"],
                row["validation_errors_json"],
                row["raw_item_json"],
            ),
        )

    totals = connection.execute(
        """
        SELECT COUNT(*) AS row_count,
               SUM(CASE WHEN validation_state = 'validated' THEN 1 ELSE 0 END) AS validated_count,
               SUM(CASE WHEN validation_state = 'quarantined' THEN 1 ELSE 0 END) AS quarantined_count
        FROM wb_order_feed_items
        WHERE page_sha256 = ? AND account_scope = ?
        """,
        (page_sha256, prepared["account_scope"]),
    ).fetchone()

    if int(totals["row_count"] or 0) != prepared["row_count"]:
        raise RuntimeError("Order Feed landing row count does not match the source page")

    return {
        "status": "staged" if inserted else "already_staged",
        "account_scope": prepared["account_scope"],
        "page_sha256": page_sha256,
        "row_count": int(totals["row_count"] or 0),
        "validated_count": int(totals["validated_count"] or 0),
        "quarantined_count": int(totals["quarantined_count"] or 0),
        "normalizer_version": prepared["normalizer_version"],
    }



def get_order_feed_landing_summary(connection: Any) -> dict[str, Any]:
    """Return aggregate landing counts only; never expose account or provider IDs."""
    tables = {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name IN ('wb_order_feed_snapshots', 'wb_order_feed_items')"
        ).fetchall()
    }
    if not {"wb_order_feed_snapshots", "wb_order_feed_items"}.issubset(tables):
        return {
            "status": "not_landed",
            "snapshot_count": 0,
            "record_count": 0,
            "validated_count": 0,
            "quarantined_count": 0,
            "last_fetched_at": None,
        }

    row = connection.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM wb_order_feed_snapshots) AS snapshot_count,
            COUNT(*) AS record_count,
            COALESCE(SUM(CASE WHEN validation_state = 'validated' THEN 1 ELSE 0 END), 0)
                AS validated_count,
            COALESCE(SUM(CASE WHEN validation_state = 'quarantined' THEN 1 ELSE 0 END), 0)
                AS quarantined_count,
            (SELECT MAX(fetched_at) FROM wb_order_feed_snapshots) AS last_fetched_at
        FROM wb_order_feed_items
        """
    ).fetchone()

    snapshot_count = int(row["snapshot_count"] or 0)
    return {
        "status": "typed_source_landing" if snapshot_count else "not_landed",
        "snapshot_count": snapshot_count,
        "record_count": int(row["record_count"] or 0),
        "validated_count": int(row["validated_count"] or 0),
        "quarantined_count": int(row["quarantined_count"] or 0),
        "last_fetched_at": row["last_fetched_at"],
    }
