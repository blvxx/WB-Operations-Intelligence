"""Typed source landing for Wildberries Statistics and stock report pages.

The landing preserves source-native metrics and identifiers. It is intentionally
separate from canonical sales, orders, stock snapshots and inventory movements.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any

from wbops.order_feed_staging import ACCOUNT_SCOPE_RE, NORMALIZER_VERSION

STATISTICS_SOURCES = {
    "wildberries_statistics_orders",
    "wildberries_statistics_sales",
}
STOCK_SOURCES = {
    "wildberries_analytics_wb_warehouses",
    "wildberries_analytics_seller_warehouses",
}
TYPED_SOURCE_LANDING_SOURCES = STATISTICS_SOURCES | STOCK_SOURCES

STATISTICS_NUMERIC_FIELDS = (
    "totalPrice",
    "discountPercent",
    "spp",
    "paymentSaleAmount",
    "finishedPrice",
    "priceWithDisc",
    "forPay",
)

SOURCE_LANDING_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS wb_source_landing_pages (
    page_sha256 TEXT NOT NULL,
    account_scope TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN (
        'wildberries_statistics_orders',
        'wildberries_statistics_sales',
        'wildberries_analytics_wb_warehouses',
        'wildberries_analytics_seller_warehouses'
    )),
    fetched_at TEXT NOT NULL,
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    validated_count INTEGER NOT NULL CHECK (validated_count >= 0),
    quarantined_count INTEGER NOT NULL CHECK (quarantined_count >= 0),
    normalizer_version TEXT NOT NULL,
    PRIMARY KEY (page_sha256, account_scope, source),
    FOREIGN KEY (page_sha256)
        REFERENCES api_staging_pages(page_sha256) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_wb_source_landing_pages_source
    ON wb_source_landing_pages(source, account_scope, fetched_at);

CREATE TABLE IF NOT EXISTS wb_source_landing_rows (
    page_sha256 TEXT NOT NULL,
    account_scope TEXT NOT NULL,
    source TEXT NOT NULL,
    row_index INTEGER NOT NULL CHECK (row_index >= 0),
    srid TEXT,
    sale_id TEXT,
    nm_id TEXT,
    chrt_id TEXT,
    supplier_article TEXT,
    barcode TEXT,
    provider_date TEXT,
    last_change_date TEXT,
    cancel_date TEXT,
    is_cancel INTEGER CHECK (is_cancel IN (0, 1) OR is_cancel IS NULL),
    is_supply INTEGER CHECK (is_supply IN (0, 1) OR is_supply IS NULL),
    is_realization INTEGER CHECK (is_realization IN (0, 1) OR is_realization IS NULL),
    warehouse_id TEXT,
    warehouse_name TEXT,
    warehouse_type TEXT,
    region_name TEXT,
    source_quantity INTEGER CHECK (source_quantity >= 0 OR source_quantity IS NULL),
    in_way_to_client INTEGER CHECK (in_way_to_client >= 0 OR in_way_to_client IS NULL),
    in_way_from_client INTEGER CHECK (in_way_from_client >= 0 OR in_way_from_client IS NULL),
    money_fields_json TEXT NOT NULL,
    validation_state TEXT NOT NULL CHECK (validation_state IN ('validated', 'quarantined')),
    validation_errors_json TEXT NOT NULL,
    raw_item_json TEXT NOT NULL,
    PRIMARY KEY (page_sha256, account_scope, source, row_index),
    FOREIGN KEY (page_sha256, account_scope, source)
        REFERENCES wb_source_landing_pages(page_sha256, account_scope, source)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_wb_source_landing_rows_scope_source
    ON wb_source_landing_rows(account_scope, source, provider_date, last_change_date);
"""


def _json_text(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _timestamp_text(value: Any) -> str | None:
    """Validate ISO timestamps while preserving WB's original Moscow-time string."""
    if not isinstance(value, str) or not value.strip():
        return None
    original = value.strip()
    try:
        datetime.fromisoformat(original.replace("Z", "+00:00"))
    except ValueError:
        return None
    return original


def _integer_identifier(value: Any, *, allow_negative: bool = False) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        parsed = value
        original = str(value)
    elif isinstance(value, str) and value.strip():
        original = value.strip()
        try:
            parsed = int(original)
        except ValueError:
            return None
        if str(parsed) != original and original not in (f"+{parsed}",):
            return None
    else:
        return None
    if parsed == 0 or (parsed < 0 and not allow_negative):
        return None
    if not -(2**63) <= parsed <= 2**63 - 1:
        return None
    return original


def _non_negative_integer(value: Any) -> int | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
        or value > 2**63 - 1
    ):
        return None
    return value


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


def _optional_integer(
    item: dict[str, Any], key: str, errors: list[str]
) -> int | None:
    value = item.get(key)
    if value is None:
        return None
    parsed = _non_negative_integer(value)
    if parsed is None:
        errors.append(f"{key}:expected_non_negative_integer")
    return parsed


def _numeric_source_fields(item: dict[str, Any], errors: list[str]) -> str:
    values: dict[str, Any] = {}
    for key in STATISTICS_NUMERIC_FIELDS:
        if key not in item or item[key] is None:
            continue
        value = item[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
        ):
            errors.append(f"{key}:expected_finite_number")
            continue
        values[key] = value
    return _json_text(values)


def _prepare_statistics_row(
    source: str, item: dict[str, Any], row_index: int
) -> dict[str, Any]:
    errors: list[str] = []
    srid = item.get("srid")
    if not isinstance(srid, str) or not srid.strip():
        errors.append("srid:missing_or_invalid")
        srid = None
    else:
        srid = srid.strip()

    sale_id = item.get("saleID")
    if source == "wildberries_statistics_sales":
        if not isinstance(sale_id, str) or not sale_id.strip():
            errors.append("saleID:missing_or_invalid")
            sale_id = None
        else:
            sale_id = sale_id.strip()
    elif sale_id is not None and not isinstance(sale_id, str):
        errors.append("saleID:expected_string")
        sale_id = None

    nm_id = _integer_identifier(item.get("nmId"))
    if nm_id is None:
        errors.append("nmId:missing_or_invalid")

    provider_date = _timestamp_text(item.get("date"))
    if provider_date is None:
        errors.append("date:missing_or_invalid")
    last_change_date = _timestamp_text(item.get("lastChangeDate"))
    if last_change_date is None:
        errors.append("lastChangeDate:missing_or_invalid")

    supplier_article = _optional_text(item, "supplierArticle", errors)
    barcode_value = item.get("barcode")
    if barcode_value is None:
        barcode = None
    elif isinstance(barcode_value, str) and barcode_value.strip():
        barcode = barcode_value
    elif isinstance(barcode_value, int) and not isinstance(barcode_value, bool):
        barcode = str(barcode_value)
    else:
        errors.append("barcode:expected_text")
        barcode = None

    warehouse_name = _optional_text(item, "warehouseName", errors)
    warehouse_type = _optional_text(item, "warehouseType", errors)
    region_name = _optional_text(item, "regionName", errors)
    cancel_date = _timestamp_text(item.get("cancelDate"))
    if item.get("cancelDate") is not None and cancel_date is None:
        errors.append("cancelDate:invalid_datetime")

    is_cancel = _optional_bool(item, "isCancel", errors)
    is_supply = _optional_bool(item, "isSupply", errors)
    is_realization = _optional_bool(item, "isRealization", errors)
    money_fields_json = _numeric_source_fields(item, errors)

    return {
        "row_index": row_index,
        "srid": srid,
        "sale_id": sale_id,
        "nm_id": nm_id,
        "chrt_id": None,
        "supplier_article": supplier_article,
        "barcode": barcode,
        "provider_date": provider_date,
        "last_change_date": last_change_date,
        "cancel_date": cancel_date,
        "is_cancel": is_cancel,
        "is_supply": is_supply,
        "is_realization": is_realization,
        "warehouse_id": None,
        "warehouse_name": warehouse_name,
        "warehouse_type": warehouse_type,
        "region_name": region_name,
        "source_quantity": None,
        "in_way_to_client": None,
        "in_way_from_client": None,
        "money_fields_json": money_fields_json,
        "validation_state": "validated" if not errors else "quarantined",
        "validation_errors_json": _json_text(errors),
        "raw_item_json": _json_text(item),
    }


def _prepare_stock_row(
    source: str, item: dict[str, Any], row_index: int
) -> dict[str, Any]:
    errors: list[str] = []
    nm_id = _integer_identifier(item.get("nmId"))
    chrt_id = _integer_identifier(item.get("chrtId"))
    warehouse_id = _integer_identifier(
        item.get("warehouseId"), allow_negative=(source == "wildberries_analytics_wb_warehouses")
    )
    if nm_id is None:
        errors.append("nmId:missing_or_invalid")
    if chrt_id is None:
        errors.append("chrtId:missing_or_invalid")
    if warehouse_id is None:
        errors.append("warehouseId:missing_or_invalid")

    warehouse_name = item.get("warehouseName")
    if not isinstance(warehouse_name, str) or not warehouse_name.strip():
        errors.append("warehouseName:missing_or_invalid")
        warehouse_name = None
    region_name = item.get("regionName")
    if not isinstance(region_name, str) or not region_name.strip():
        errors.append("regionName:missing_or_invalid")
        region_name = None

    source_quantity = _optional_integer(item, "quantity", errors)
    if source_quantity is None and "quantity" not in item:
        errors.append("quantity:missing_or_invalid")
    in_way_to_client = _optional_integer(item, "inWayToClient", errors)
    in_way_from_client = _optional_integer(item, "inWayFromClient", errors)

    return {
        "row_index": row_index,
        "srid": None,
        "sale_id": None,
        "nm_id": nm_id,
        "chrt_id": chrt_id,
        "supplier_article": None,
        "barcode": None,
        "provider_date": None,
        "last_change_date": None,
        "cancel_date": None,
        "is_cancel": None,
        "is_supply": None,
        "is_realization": None,
        "warehouse_id": warehouse_id,
        "warehouse_name": warehouse_name,
        "warehouse_type": None,
        "region_name": region_name,
        "source_quantity": source_quantity,
        "in_way_to_client": in_way_to_client,
        "in_way_from_client": in_way_from_client,
        "money_fields_json": "{}",
        "validation_state": "validated" if not errors else "quarantined",
        "validation_errors_json": _json_text(errors),
        "raw_item_json": _json_text(item),
    }


def prepare_source_landing(
    payload: dict[str, Any], account_scope: str | None
) -> dict[str, Any]:
    """Prepare a typed, source-native landing without canonical business mapping."""
    source = payload.get("source")
    if source not in TYPED_SOURCE_LANDING_SOURCES:
        raise ValueError(f"Source does not support this typed landing: {source!r}")
    if not isinstance(account_scope, str) or not ACCOUNT_SCOPE_RE.fullmatch(account_scope.strip()):
        raise ValueError(
            "Typed Statistics/stock landing requires --account-scope using a non-secret alias "
            "(1-64 letters, digits, dot, underscore or hyphen)"
        )
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("Typed source landing items must be an array")

    if source in STATISTICS_SOURCES:
        rows = [
            _prepare_statistics_row(source, item, index)
            for index, item in enumerate(items)
        ]
    else:
        rows = [
            _prepare_stock_row(source, item, index)
            for index, item in enumerate(items)
        ]

    validated_count = sum(row["validation_state"] == "validated" for row in rows)
    return {
        "source": source,
        "account_scope": account_scope.strip(),
        "rows": rows,
        "row_count": len(rows),
        "validated_count": validated_count,
        "quarantined_count": len(rows) - validated_count,
        "normalizer_version": NORMALIZER_VERSION,
    }


def create_source_landing_schema(connection: Any) -> None:
    """Create additive typed landing tables without altering canonical tables."""
    connection.executescript(SOURCE_LANDING_SCHEMA_SQL)


def persist_source_landing(
    connection: Any,
    *,
    prepared: dict[str, Any],
    page_sha256: str,
    fetched_at: str,
) -> dict[str, Any]:
    source = prepared["source"]
    scope = prepared["account_scope"]
    cursor = connection.execute(
        """
        INSERT OR IGNORE INTO wb_source_landing_pages (
            page_sha256, account_scope, source, fetched_at, row_count,
            validated_count, quarantined_count, normalizer_version
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            page_sha256,
            scope,
            source,
            fetched_at,
            prepared["row_count"],
            prepared["validated_count"],
            prepared["quarantined_count"],
            prepared["normalizer_version"],
        ),
    )
    inserted = cursor.rowcount == 1

    for row in prepared["rows"]:
        connection.execute(
            """
            INSERT OR IGNORE INTO wb_source_landing_rows (
                page_sha256, account_scope, source, row_index, srid, sale_id,
                nm_id, chrt_id, supplier_article, barcode, provider_date,
                last_change_date, cancel_date, is_cancel, is_supply, is_realization,
                warehouse_id, warehouse_name, warehouse_type, region_name,
                source_quantity, in_way_to_client, in_way_from_client,
                money_fields_json, validation_state, validation_errors_json, raw_item_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                page_sha256,
                scope,
                source,
                row["row_index"],
                row["srid"],
                row["sale_id"],
                row["nm_id"],
                row["chrt_id"],
                row["supplier_article"],
                row["barcode"],
                row["provider_date"],
                row["last_change_date"],
                row["cancel_date"],
                row["is_cancel"],
                row["is_supply"],
                row["is_realization"],
                row["warehouse_id"],
                row["warehouse_name"],
                row["warehouse_type"],
                row["region_name"],
                row["source_quantity"],
                row["in_way_to_client"],
                row["in_way_from_client"],
                row["money_fields_json"],
                row["validation_state"],
                row["validation_errors_json"],
                row["raw_item_json"],
            ),
        )

    totals = connection.execute(
        """
        SELECT COUNT(*) AS row_count,
               COALESCE(SUM(CASE WHEN validation_state = 'validated' THEN 1 ELSE 0 END), 0)
                   AS validated_count,
               COALESCE(SUM(CASE WHEN validation_state = 'quarantined' THEN 1 ELSE 0 END), 0)
                   AS quarantined_count
        FROM wb_source_landing_rows
        WHERE page_sha256 = ? AND account_scope = ? AND source = ?
        """,
        (page_sha256, scope, source),
    ).fetchone()
    if int(totals["row_count"] or 0) != prepared["row_count"]:
        raise RuntimeError("Typed source landing row count does not match the source page")

    return {
        "status": "staged" if inserted else "already_staged",
        "source": source,
        "account_scope": scope,
        "page_sha256": page_sha256,
        "row_count": int(totals["row_count"] or 0),
        "validated_count": int(totals["validated_count"] or 0),
        "quarantined_count": int(totals["quarantined_count"] or 0),
        "normalizer_version": prepared["normalizer_version"],
    }


def get_source_landing_summaries(connection: Any) -> dict[str, dict[str, Any]]:
    """Return aggregate per-source counts only; never expose seller rows or IDs."""
    sources = {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name IN ('wb_source_landing_pages', 'wb_source_landing_rows')"
        ).fetchall()
    }
    source_list = sorted(TYPED_SOURCE_LANDING_SOURCES)
    if not {"wb_source_landing_pages", "wb_source_landing_rows"}.issubset(sources):
        return {
            source: {
                "status": "not_landed",
                "page_count": 0,
                "record_count": 0,
                "validated_count": 0,
                "quarantined_count": 0,
                "last_fetched_at": None,
            }
            for source in source_list
        }

    rows = connection.execute(
        """
        SELECT p.source, COUNT(DISTINCT p.page_sha256 || ':' || p.account_scope) AS page_count,
               COUNT(r.row_index) AS record_count,
               COALESCE(SUM(CASE WHEN r.validation_state = 'validated' THEN 1 ELSE 0 END), 0)
                   AS validated_count,
               COALESCE(SUM(CASE WHEN r.validation_state = 'quarantined' THEN 1 ELSE 0 END), 0)
                   AS quarantined_count,
               MAX(p.fetched_at) AS last_fetched_at
        FROM wb_source_landing_pages p
        LEFT JOIN wb_source_landing_rows r
          ON r.page_sha256 = p.page_sha256
         AND r.account_scope = p.account_scope
         AND r.source = p.source
        GROUP BY p.source
        """
    ).fetchall()
    summaries = {
        row["source"]: {
            "status": "typed_source_landing",
            "page_count": int(row["page_count"] or 0),
            "record_count": int(row["record_count"] or 0),
            "validated_count": int(row["validated_count"] or 0),
            "quarantined_count": int(row["quarantined_count"] or 0),
            "last_fetched_at": row["last_fetched_at"],
        }
        for row in rows
    }
    for source in source_list:
        summaries.setdefault(
            source,
            {
                "status": "not_landed",
                "page_count": 0,
                "record_count": 0,
                "validated_count": 0,
                "quarantined_count": 0,
                "last_fetched_at": None,
            },
        )
    return summaries
