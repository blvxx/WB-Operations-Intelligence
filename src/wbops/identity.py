"""Account-scoped external product and warehouse identifier crosswalks."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from wbops.db import connect, init_db

PRODUCT_IDENTIFIER_TYPES = frozenset({"supplier_article", "nm_id", "chrt_id", "barcode"})
WAREHOUSE_TYPES = frozenset({"wb", "seller"})


def _required_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _provider_id(value: str | int, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{label} must be a non-empty string or integer")
    result = str(value).strip()
    if not result:
        raise ValueError(f"{label} must not be empty")
    return result


def _product_identifier(identifier_type: str, value: str | int) -> str:
    kind = _required_text(identifier_type, "identifier_type")
    if kind not in PRODUCT_IDENTIFIER_TYPES:
        allowed = ", ".join(sorted(PRODUCT_IDENTIFIER_TYPES))
        raise ValueError(f"identifier_type must be one of: {allowed}")
    if kind == "barcode" and not isinstance(value, str):
        raise ValueError("barcode must be supplied as text to preserve leading zeroes")
    result = _provider_id(value, "identifier_value")
    if kind in {"nm_id", "chrt_id"}:
        if not result.isascii() or not result.isdecimal() or int(result) <= 0:
            raise ValueError(f"{kind} must contain a positive decimal identifier")
    return result


def _observed_at(value: str | None) -> str:
    if value is None:
        parsed = datetime.now(UTC)
    else:
        if not isinstance(value, str):
            raise ValueError("observed_at must be an ISO-8601 datetime with timezone")
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(
                "observed_at must be an ISO-8601 datetime with timezone"
            ) from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("observed_at must include a timezone")
        parsed = parsed.astimezone(UTC)
    return parsed.isoformat(timespec="seconds").replace("+00:00", "Z")


def register_product_identifier(
    identifier_type: str,
    identifier_value: str | int,
    sku: str,
    *,
    account_scope: str,
    source: str,
    provider: str = "wildberries",
    observed_at: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, str]:
    """Register or refresh an external product ID without permitting reassignment."""
    kind = _required_text(identifier_type, "identifier_type")
    value = _product_identifier(kind, identifier_value)
    canonical_sku = _required_text(sku, "sku")
    scope = _required_text(account_scope, "account_scope")
    provider_name = _required_text(provider, "provider")
    source_name = _required_text(source, "source")
    timestamp = _observed_at(observed_at)

    init_db(db_path)
    with connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        product = connection.execute(
            "SELECT 1 FROM products WHERE sku = ?", (canonical_sku,)
        ).fetchone()
        if product is None:
            raise ValueError(f"Unknown canonical SKU: {canonical_sku}")

        key = (provider_name, scope, kind, value)
        existing = connection.execute(
            """
            SELECT sku, last_seen_at FROM product_identifiers
            WHERE provider = ? AND account_scope = ?
              AND identifier_type = ? AND identifier_value = ?
            """,
            key,
        ).fetchone()
        if existing and existing["sku"] != canonical_sku:
            raise ValueError(
                f"Product identifier {kind}={value!r} is already mapped "
                f"to SKU {existing['sku']!r}"
            )
        if existing:
            newer = timestamp >= existing["last_seen_at"]
            connection.execute(
                """
                UPDATE product_identifiers
                SET last_seen_at = CASE WHEN ? THEN ? ELSE last_seen_at END,
                    last_seen_source = CASE WHEN ? THEN ? ELSE last_seen_source END
                WHERE provider = ? AND account_scope = ?
                  AND identifier_type = ? AND identifier_value = ?
                """,
                (newer, timestamp, newer, source_name, *key),
            )
        else:
            connection.execute(
                """
                INSERT INTO product_identifiers (
                    provider, account_scope, identifier_type, identifier_value, sku,
                    first_seen_at, last_seen_at, first_seen_source, last_seen_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    provider_name, scope, kind, value, canonical_sku,
                    timestamp, timestamp, source_name, source_name,
                ),
            )

    return {
        "provider": provider_name,
        "account_scope": scope,
        "identifier_type": kind,
        "identifier_value": value,
        "sku": canonical_sku,
        "observed_at": timestamp,
    }


def resolve_product_identifier(
    identifier_type: str,
    identifier_value: str | int,
    *,
    account_scope: str,
    provider: str = "wildberries",
    db_path: str | Path | None = None,
) -> str | None:
    """Resolve an external product ID to a canonical SKU within one account scope."""
    kind = _required_text(identifier_type, "identifier_type")
    value = _product_identifier(kind, identifier_value)
    scope = _required_text(account_scope, "account_scope")
    provider_name = _required_text(provider, "provider")
    init_db(db_path)
    with connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT sku FROM product_identifiers
            WHERE provider = ? AND account_scope = ?
              AND identifier_type = ? AND identifier_value = ?
            """,
            (provider_name, scope, kind, value),
        ).fetchone()
    return str(row["sku"]) if row else None


def register_warehouse_identifier(
    warehouse_type: str,
    provider_warehouse_id: str | int,
    canonical_warehouse: str,
    *,
    account_scope: str,
    source: str,
    provider: str = "wildberries",
    display_name: str | None = None,
    region_name: str | None = None,
    observed_at: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, str]:
    """Register or refresh a stable provider warehouse ID, not its display label."""
    kind = _required_text(warehouse_type, "warehouse_type")
    if kind not in WAREHOUSE_TYPES:
        raise ValueError("warehouse_type must be 'wb' or 'seller'")
    external_id = _provider_id(provider_warehouse_id, "provider_warehouse_id")
    if not external_id.isascii() or not external_id.isdecimal() or int(external_id) <= 0:
        raise ValueError("provider_warehouse_id must contain a positive decimal identifier")
    canonical = _required_text(canonical_warehouse, "canonical_warehouse")
    scope = _required_text(account_scope, "account_scope")
    provider_name = _required_text(provider, "provider")
    source_name = _required_text(source, "source")
    display = (
        display_name.strip()
        if isinstance(display_name, str) and display_name.strip()
        else None
    )
    region = (
        region_name.strip()
        if isinstance(region_name, str) and region_name.strip()
        else None
    )
    timestamp = _observed_at(observed_at)

    init_db(db_path)
    with connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        key = (provider_name, scope, kind, external_id)
        existing = connection.execute(
            """
            SELECT canonical_warehouse, last_seen_at FROM warehouse_identifiers
            WHERE provider = ? AND account_scope = ?
              AND warehouse_type = ? AND provider_warehouse_id = ?
            """,
            key,
        ).fetchone()
        if existing and existing["canonical_warehouse"] != canonical:
            raise ValueError(
                f"Warehouse identifier {kind}:{external_id!r} is already mapped "
                f"to canonical warehouse {existing['canonical_warehouse']!r}"
            )
        if existing:
            newer = timestamp >= existing["last_seen_at"]
            connection.execute(
                """
                UPDATE warehouse_identifiers
                SET display_name = COALESCE(?, display_name),
                    region_name = COALESCE(?, region_name),
                    last_seen_at = CASE WHEN ? THEN ? ELSE last_seen_at END,
                    last_seen_source = CASE WHEN ? THEN ? ELSE last_seen_source END
                WHERE provider = ? AND account_scope = ?
                  AND warehouse_type = ? AND provider_warehouse_id = ?
                """,
                (display, region, newer, timestamp, newer, source_name, *key),
            )
        else:
            connection.execute(
                """
                INSERT INTO warehouse_identifiers (
                    provider, account_scope, warehouse_type, provider_warehouse_id,
                    canonical_warehouse, display_name, region_name,
                    first_seen_at, last_seen_at, first_seen_source, last_seen_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    provider_name, scope, kind, external_id, canonical, display, region,
                    timestamp, timestamp, source_name, source_name,
                ),
            )

    return {
        "provider": provider_name,
        "account_scope": scope,
        "warehouse_type": kind,
        "provider_warehouse_id": external_id,
        "canonical_warehouse": canonical,
        "observed_at": timestamp,
    }


def resolve_warehouse_identifier(
    warehouse_type: str,
    provider_warehouse_id: str | int,
    *,
    account_scope: str,
    provider: str = "wildberries",
    db_path: str | Path | None = None,
) -> str | None:
    """Resolve a stable provider warehouse ID to the canonical warehouse label."""
    kind = _required_text(warehouse_type, "warehouse_type")
    if kind not in WAREHOUSE_TYPES:
        raise ValueError("warehouse_type must be 'wb' or 'seller'")
    external_id = _provider_id(provider_warehouse_id, "provider_warehouse_id")
    if not external_id.isascii() or not external_id.isdecimal() or int(external_id) <= 0:
        raise ValueError("provider_warehouse_id must contain a positive decimal identifier")
    scope = _required_text(account_scope, "account_scope")
    provider_name = _required_text(provider, "provider")
    init_db(db_path)
    with connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT canonical_warehouse FROM warehouse_identifiers
            WHERE provider = ? AND account_scope = ?
              AND warehouse_type = ? AND provider_warehouse_id = ?
            """,
            (provider_name, scope, kind, external_id),
        ).fetchone()
    return str(row["canonical_warehouse"]) if row else None


def get_identity_summary(db_path: str | Path | None = None) -> dict[str, Any]:
    """Return registry counts only; callers must not expose raw identifier values."""
    init_db(db_path)
    with connect(db_path) as connection:
        products = int(
            connection.execute("SELECT COUNT(*) FROM product_identifiers").fetchone()[0]
        )
        warehouses = int(
            connection.execute("SELECT COUNT(*) FROM warehouse_identifiers").fetchone()[0]
        )
    return {
        "status": "configured" if products or warehouses else "empty",
        "product_identifier_count": products,
        "warehouse_identifier_count": warehouses,
    }
