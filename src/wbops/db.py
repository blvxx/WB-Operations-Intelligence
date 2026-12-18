"""SQLite schema and read-only analytics queries."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(os.getenv("WBOPS_DB_PATH", "data/wbops.db"))


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or DEFAULT_DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db(db_path: str | Path | None = None) -> None:
    with connect(db_path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                sku TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS product_identifiers (
                provider TEXT NOT NULL CHECK (length(trim(provider)) > 0),
                account_scope TEXT NOT NULL CHECK (length(trim(account_scope)) > 0),
                identifier_type TEXT NOT NULL CHECK (
                    identifier_type IN ('supplier_article', 'nm_id', 'chrt_id', 'barcode')
                ),
                identifier_value TEXT NOT NULL CHECK (length(trim(identifier_value)) > 0),
                sku TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                first_seen_source TEXT NOT NULL,
                last_seen_source TEXT NOT NULL,
                PRIMARY KEY (provider, account_scope, identifier_type, identifier_value),
                FOREIGN KEY (sku) REFERENCES products(sku) DEFERRABLE INITIALLY DEFERRED
            );
            CREATE INDEX IF NOT EXISTS idx_product_identifiers_sku
                ON product_identifiers(sku);

            CREATE TABLE IF NOT EXISTS warehouse_identifiers (
                provider TEXT NOT NULL CHECK (length(trim(provider)) > 0),
                account_scope TEXT NOT NULL CHECK (length(trim(account_scope)) > 0),
                warehouse_type TEXT NOT NULL CHECK (warehouse_type IN ('wb', 'seller')),
                provider_warehouse_id TEXT NOT NULL
                    CHECK (length(trim(provider_warehouse_id)) > 0),
                canonical_warehouse TEXT NOT NULL
                    CHECK (length(trim(canonical_warehouse)) > 0),
                display_name TEXT,
                region_name TEXT,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                first_seen_source TEXT NOT NULL,
                last_seen_source TEXT NOT NULL,
                PRIMARY KEY (
                    provider, account_scope, warehouse_type, provider_warehouse_id
                )
            );
            CREATE INDEX IF NOT EXISTS idx_warehouse_identifiers_canonical
                ON warehouse_identifiers(canonical_warehouse);

            CREATE TABLE IF NOT EXISTS sales (
                record_id TEXT PRIMARY KEY,
                occurred_at TEXT NOT NULL,
                sku TEXT NOT NULL,
                warehouse TEXT NOT NULL,
                operation TEXT NOT NULL CHECK (operation IN ('sale', 'return')),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                amount REAL NOT NULL CHECK (amount >= 0)
            );
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                sku TEXT NOT NULL,
                warehouse TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                unit_price REAL NOT NULL CHECK (unit_price >= 0),
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stock_snapshots (
                sku TEXT NOT NULL,
                warehouse TEXT NOT NULL,
                snapshot_date TEXT NOT NULL,
                on_hand INTEGER NOT NULL CHECK (on_hand >= 0),
                reserved INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),
                in_way_to_client INTEGER NOT NULL DEFAULT 0 CHECK (in_way_to_client >= 0),
                in_way_from_client INTEGER NOT NULL DEFAULT 0 CHECK (in_way_from_client >= 0),
                PRIMARY KEY (sku, warehouse, snapshot_date)
            );
            CREATE TABLE IF NOT EXISTS inventory_movements (
                movement_id TEXT PRIMARY KEY,
                occurred_at TEXT NOT NULL,
                sku TEXT NOT NULL,
                warehouse TEXT NOT NULL,
                movement_type TEXT NOT NULL CHECK (
                    movement_type IN ('receipt', 'sale', 'return', 'transfer_in', 'transfer_out', 'writeoff')
                ),
                quantity INTEGER NOT NULL CHECK (quantity > 0)
            );
            CREATE TABLE IF NOT EXISTS dataset_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS api_staging_pages (
                page_sha256 TEXT PRIMARY KEY CHECK (length(page_sha256) = 64),
                source TEXT NOT NULL CHECK (
                    source IN (
                        'wildberries_statistics_orders',
                        'wildberries_statistics_sales',
                        'wildberries_analytics_wb_warehouses',
                        'wildberries_analytics_seller_warehouses',
                        'wildberries_analytics_order_feed'
                    )
                ),
                fetched_at TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                row_count INTEGER NOT NULL CHECK (row_count >= 0),
                request_json TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_api_staging_fetched
                ON api_staging_pages(fetched_at);
            CREATE INDEX IF NOT EXISTS idx_api_staging_source
                ON api_staging_pages(source, fetched_at);
            CREATE INDEX IF NOT EXISTS idx_sales_date ON sales(occurred_at);
            CREATE INDEX IF NOT EXISTS idx_sales_sku_wh ON sales(sku, warehouse);
            CREATE INDEX IF NOT EXISTS idx_stock_date ON stock_snapshots(snapshot_date);
            CREATE INDEX IF NOT EXISTS idx_movements_date ON inventory_movements(occurred_at);
            """
        )

        # Rebuild only the raw staging table when upgrading an existing four-source database.
        # All existing pages, checksums and timestamps are copied unchanged.
        staging_schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'api_staging_pages'"
        ).fetchone()
        if staging_schema and "wildberries_analytics_order_feed" not in staging_schema["sql"]:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                CREATE TABLE api_staging_pages_next (
                    page_sha256 TEXT PRIMARY KEY CHECK (length(page_sha256) = 64),
                    source TEXT NOT NULL CHECK (
                        source IN (
                            'wildberries_statistics_orders',
                            'wildberries_statistics_sales',
                            'wildberries_analytics_wb_warehouses',
                            'wildberries_analytics_seller_warehouses',
                            'wildberries_analytics_order_feed'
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
                INSERT INTO api_staging_pages_next
                    (page_sha256, source, fetched_at, imported_at, row_count,
                     request_json, payload_json)
                SELECT page_sha256, source, fetched_at, imported_at, row_count,
                       request_json, payload_json
                FROM api_staging_pages
                """
            )
            connection.execute("DROP TABLE api_staging_pages")
            connection.execute(
                "ALTER TABLE api_staging_pages_next RENAME TO api_staging_pages"
            )
            connection.execute(
                "CREATE INDEX idx_api_staging_fetched ON api_staging_pages(fetched_at)"
            )
            connection.execute(
                "CREATE INDEX idx_api_staging_source ON api_staging_pages(source, fetched_at)"
            )


def get_meta(db_path: str | Path | None = None) -> dict[str, str]:
    init_db(db_path)
    with connect(db_path) as connection:
        rows = connection.execute("SELECT key, value FROM dataset_meta").fetchall()
    return {row["key"]: row["value"] for row in rows}


def get_summary(db_path: str | Path | None = None) -> dict[str, Any]:
    init_db(db_path)
    with connect(db_path) as connection:
        sales = connection.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN operation = 'sale' THEN amount ELSE 0 END), 0) AS gross_sales,
                COALESCE(SUM(CASE WHEN operation = 'return' THEN amount ELSE 0 END), 0) AS returns_amount,
                COALESCE(SUM(CASE WHEN operation = 'sale' THEN quantity ELSE 0 END), 0) AS sold_units,
                COALESCE(SUM(CASE WHEN operation = 'return' THEN quantity ELSE 0 END), 0) AS returned_units,
                COUNT(CASE WHEN operation = 'sale' THEN 1 END) AS sales_count,
                COUNT(CASE WHEN operation = 'return' THEN 1 END) AS returns_count
            FROM sales
            """
        ).fetchone()
        orders = connection.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status IN ('new', 'processing') THEN 1 ELSE 0 END) AS open_count,
                   SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count
            FROM orders
            """
        ).fetchone()
        stock = connection.execute(
            """
            SELECT COALESCE(SUM(on_hand), 0) AS on_hand,
                   COALESCE(SUM(MAX(on_hand - reserved - in_way_to_client, 0)), 0) AS available,
                   COUNT(DISTINCT sku) AS sku_count,
                   COUNT(DISTINCT warehouse) AS warehouse_count,
                   MAX(snapshot_date) AS snapshot_date
            FROM stock_snapshots
            WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM stock_snapshots)
            """
        ).fetchone()
    meta = get_meta(db_path)
    gross = float(sales["gross_sales"] or 0)
    returns = float(sales["returns_amount"] or 0)
    return {
        "gross_sales": round(gross, 2),
        "returns_amount": round(returns, 2),
        "net_sales": round(gross - returns, 2),
        "sold_units": int(sales["sold_units"] or 0),
        "returned_units": int(sales["returned_units"] or 0),
        "sales_count": int(sales["sales_count"] or 0),
        "returns_count": int(sales["returns_count"] or 0),
        "orders_count": int(orders["total"] or 0),
        "open_orders": int(orders["open_count"] or 0),
        "cancelled_orders": int(orders["cancelled_count"] or 0),
        "stock_on_hand": int(stock["on_hand"] or 0),
        "available_stock": int(stock["available"] or 0),
        "sku_count": int(stock["sku_count"] or 0),
        "warehouse_count": int(stock["warehouse_count"] or 0),
        "snapshot_date": stock["snapshot_date"],
        "source_kind": meta.get("source_kind", "empty"),
        "source_label": meta.get("source_label", "No dataset loaded"),
        "inventory_movements_complete": meta.get("inventory_movements_complete", "false").lower() == "true",
        "loaded_at": meta.get("loaded_at"),
    }


def get_daily_sales(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as connection:
        rows = connection.execute(
            """
            SELECT substr(occurred_at, 1, 10) AS day,
                   ROUND(SUM(CASE WHEN operation = 'sale' THEN amount ELSE -amount END), 2) AS net_sales
            FROM sales
            GROUP BY day
            ORDER BY day
            """
        ).fetchall()
    return [{"date": row["day"], "net_sales": float(row["net_sales"] or 0)} for row in rows]


def get_stock_risks(
    db_path: str | Path | None = None, threshold_days: float = 7.0
) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as connection:
        latest = connection.execute("SELECT MAX(snapshot_date) FROM stock_snapshots").fetchone()[0]
        if latest is None:
            return []
        rows = connection.execute(
            """
            SELECT s.sku, p.name, s.warehouse, s.on_hand, s.reserved, s.in_way_to_client,
                   COALESCE(SUM(CASE WHEN x.operation = 'sale' THEN x.quantity ELSE 0 END), 0) AS sold
            FROM stock_snapshots s
            LEFT JOIN products p ON p.sku = s.sku
            LEFT JOIN sales x
              ON x.sku = s.sku AND x.warehouse = s.warehouse
             AND substr(x.occurred_at, 1, 10) > date(?, '-14 day')
             AND substr(x.occurred_at, 1, 10) <= ?
            WHERE s.snapshot_date = ?
            GROUP BY s.sku, p.name, s.warehouse, s.on_hand, s.reserved, s.in_way_to_client
            ORDER BY s.sku, s.warehouse
            """,
            (latest, latest, latest),
        ).fetchall()
    result = []
    for row in rows:
        available = max(int(row["on_hand"]) - int(row["reserved"]) - int(row["in_way_to_client"]), 0)
        average_daily = float(row["sold"] or 0) / 14.0
        cover = available / average_daily if average_daily > 0 else None
        if available == 0:
            level = "out_of_stock"
        elif cover is not None and cover < threshold_days:
            level = "critical" if cover < 3 else "low"
        else:
            level = "ok"
        result.append(
            {
                "sku": row["sku"],
                "name": row["name"] or row["sku"],
                "warehouse": row["warehouse"],
                "on_hand": int(row["on_hand"]),
                "available": available,
                "average_daily_sales_14d": round(average_daily, 2),
                "days_of_cover": round(cover, 1) if cover is not None else None,
                "risk_level": level,
            }
        )
    return result


def get_reconciliation(db_path: str | Path | None = None) -> dict[str, Any]:
    init_db(db_path)
    meta = get_meta(db_path)
    if meta.get("inventory_movements_complete", "false").lower() != "true":
        return {
            "status": "not_verifiable",
            "reason": (
                "The source manifest does not confirm complete inventory movements. "
                "Sales and stock snapshots alone are not enough to prove a stock discrepancy."
            ),
            "reconciliation_passed": None,
            "rows": [],
        }

    with connect(db_path) as connection:
        dates = connection.execute(
            "SELECT MIN(snapshot_date), MAX(snapshot_date) FROM stock_snapshots"
        ).fetchone()
        opening_date, closing_date = dates[0], dates[1]
        if not opening_date or not closing_date or opening_date == closing_date:
            return {
                "status": "not_verifiable",
                "reason": "Reconciliation requires at least two stock snapshots on different dates.",
                "reconciliation_passed": None,
                "rows": [],
            }
        opening_rows = connection.execute(
            "SELECT * FROM stock_snapshots WHERE snapshot_date = ? ORDER BY sku, warehouse", (opening_date,)
        ).fetchall()
        closing_rows = connection.execute(
            "SELECT * FROM stock_snapshots WHERE snapshot_date = ? ORDER BY sku, warehouse", (closing_date,)
        ).fetchall()
        movements = connection.execute(
            """
            SELECT sku, warehouse, movement_type, SUM(quantity) AS quantity
            FROM inventory_movements
            WHERE substr(occurred_at, 1, 10) > ? AND substr(occurred_at, 1, 10) <= ?
            GROUP BY sku, warehouse, movement_type
            """,
            (opening_date, closing_date),
        ).fetchall()

    movement_map: dict[tuple[str, str], dict[str, int]] = {}
    for movement in movements:
        key = (movement["sku"], movement["warehouse"])
        movement_map.setdefault(key, {})[movement["movement_type"]] = int(movement["quantity"])

    closing_map = {(row["sku"], row["warehouse"]): row for row in closing_rows}
    results = []
    for opening in opening_rows:
        key = (opening["sku"], opening["warehouse"])
        closing = closing_map.get(key)
        if closing is None:
            results.append(
                {"sku": key[0], "warehouse": key[1], "status": "not_verifiable",
                 "reason": "Closing snapshot is missing"}
            )
            continue
        sums = movement_map.get(key, {})
        expected = (
            int(opening["on_hand"])
            + sums.get("receipt", 0)
            + sums.get("return", 0)
            + sums.get("transfer_in", 0)
            - sums.get("sale", 0)
            - sums.get("transfer_out", 0)
            - sums.get("writeoff", 0)
        )
        actual = int(closing["on_hand"])
        difference = actual - expected
        results.append(
            {
                "sku": key[0],
                "warehouse": key[1],
                "opening_stock": int(opening["on_hand"]),
                "expected_closing_stock": expected,
                "actual_closing_stock": actual,
                "difference": difference,
                "status": "balanced" if difference == 0 else "discrepancy",
            }
        )
    opening_keys = {(row["sku"], row["warehouse"]) for row in opening_rows}
    for closing in closing_rows:
        key = (closing["sku"], closing["warehouse"])
        if key not in opening_keys:
            results.append(
                {
                    "sku": key[0],
                    "warehouse": key[1],
                    "status": "not_verifiable",
                    "reason": "Opening snapshot is missing",
                }
            )
    snapshot_keys = opening_keys | {
        (row["sku"], row["warehouse"]) for row in closing_rows
    }
    for key in movement_map:
        if key not in snapshot_keys:
            results.append(
                {
                    "sku": key[0],
                    "warehouse": key[1],
                    "status": "not_verifiable",
                    "reason": "Movement has no matching opening or closing snapshot",
                }
            )
    discrepancies = sum(row.get("status") == "discrepancy" for row in results)
    unverifiable = sum(row.get("status") == "not_verifiable" for row in results)
    return {
        # "verified" means the source scope can be compared. A separate boolean
        # says whether every checked SKU / warehouse actually balances.
        "status": "verified" if not unverifiable else "partially_verifiable",
        "reconciliation_passed": discrepancies == 0 and unverifiable == 0,
        "opening_date": opening_date,
        "closing_date": closing_date,
        "rows": results,
        "discrepancy_count": discrepancies,
        "not_verifiable_count": unverifiable,
    }
