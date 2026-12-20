"""Read-only, evidence-bounded summaries of collected Wildberries stock pages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from wbops.db import connect, init_db
from wbops.order_feed_staging import ACCOUNT_SCOPE_RE

WB_STOCK_SOURCE = "wildberries_analytics_wb_warehouses"
SELLER_STOCK_SOURCE = "wildberries_analytics_seller_warehouses"
STOCK_SOURCES = (WB_STOCK_SOURCE, SELLER_STOCK_SOURCE)

SOURCE_METADATA = {
    WB_STOCK_SOURCE: {
        "label": "Склады Wildberries",
        "quantity_label": "Доступно для добавления в корзину",
        "meaning": (
            "quantity — количество, доступное покупателю для добавления в корзину. "
            "Это не физический остаток. Поля транзита учитываются отдельно."
        ),
    },
    SELLER_STOCK_SOURCE: {
        "label": "Склады продавца",
        "quantity_label": "Количество по отчёту складов продавца",
        "meaning": (
            "quantity — исходное количество из отчёта складов продавца. "
            "До подтверждения семантики оно не считается физическим остатком."
        ),
    },
}

_REQUIRED_TABLES = {
    "wb_collection_cursors",
    "wb_collection_pages",
    "wb_source_landing_pages",
    "wb_source_landing_rows",
}


def _existing_tables(connection: Any) -> set[str]:
    return {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }


def list_source_stock_scopes(db_path: str | Path | None = None) -> list[str]:
    """List non-secret account aliases with at least one stock collection run."""
    init_db(db_path)
    with connect(db_path) as connection:
        if "wb_collection_cursors" not in _existing_tables(connection):
            return []
        rows = connection.execute(
            """
            SELECT DISTINCT account_scope
            FROM wb_collection_cursors
            WHERE source IN (?, ?)
            ORDER BY account_scope
            """,
            STOCK_SOURCES,
        ).fetchall()
    return [
        row["account_scope"]
        for row in rows
        if isinstance(row["account_scope"], str)
        and ACCOUNT_SCOPE_RE.fullmatch(row["account_scope"])
    ]


def _empty_source_summary(source: str, status: str) -> dict[str, Any]:
    metadata = SOURCE_METADATA[source]
    return {
        "source": source,
        "label": metadata["label"],
        "quantity_label": metadata["quantity_label"],
        "meaning": metadata["meaning"],
        "status": status,
        "collection_status": None,
        "latest_attempt_status": None,
        "using_previous_complete_run": False,
        "page_count": 0,
        "landing_page_count": 0,
        "row_count": 0,
        "validated_count": 0,
        "quarantined_count": 0,
        "distinct_product_count": 0,
        "distinct_variant_count": 0,
        "distinct_warehouse_count": 0,
        "duplicate_row_count": 0,
        "validated_quantity_subtotal": 0,
        "quantity_total": None,
        "in_way_to_client_total": None,
        "in_way_from_client_total": None,
        "transit_metrics_complete": False,
        "observed_from": None,
        "observed_to": None,
        "filter_applied": False,
        "filter_item_count": 0,
    }


def _summarize_source(
    connection: Any, source: str, account_scope: str
) -> dict[str, Any]:
    cursors = connection.execute(
        """
        SELECT *
        FROM wb_collection_cursors
        WHERE source = ? AND account_scope = ?
        ORDER BY updated_at DESC, created_at DESC, query_sha256 DESC
        """,
        (source, account_scope),
    ).fetchall()
    if not cursors:
        return _empty_source_summary(source, "not_collected")

    latest = cursors[0]
    completed = next((row for row in cursors if row["status"] == "complete"), None)
    if completed is None:
        result = _empty_source_summary(source, "no_complete_collection")
        result["latest_attempt_status"] = latest["status"]
        return result

    selected = completed
    query_sha256 = selected["query_sha256"]
    result = _empty_source_summary(source, "complete")
    result["collection_status"] = selected["status"]
    result["latest_attempt_status"] = latest["status"]
    result["using_previous_complete_run"] = (
        latest["query_sha256"] != query_sha256 or latest["status"] != "complete"
    )

    try:
        query = json.loads(selected["query_json"])
        parameters = query.get("parameters", {})
        nm_ids = parameters.get("nm_ids", [])
        if not isinstance(nm_ids, list):
            raise ValueError("Invalid collection filter metadata")
        result["filter_applied"] = bool(nm_ids)
        result["filter_item_count"] = len(nm_ids)
    except (TypeError, ValueError, json.JSONDecodeError):
        result["status"] = "integrity_mismatch"
        return result

    journal = connection.execute(
        """
        SELECT COUNT(*) AS page_count,
               COALESCE(SUM(row_count), 0) AS record_count,
               MIN(fetched_at) AS observed_from,
               MAX(fetched_at) AS observed_to
        FROM wb_collection_pages
        WHERE source = ? AND account_scope = ? AND query_sha256 = ?
        """,
        (source, account_scope, query_sha256),
    ).fetchone()

    raw = connection.execute(
        """
        SELECT COUNT(*) AS page_count,
               COALESCE(SUM(p.row_count), 0) AS record_count,
               COALESCE(SUM(
                   CASE WHEN s.row_count = p.row_count THEN 0 ELSE 1 END
               ), 0) AS row_count_mismatches
        FROM wb_collection_pages p
        LEFT JOIN api_staging_pages s ON s.page_sha256 = p.page_sha256
        WHERE p.source = ? AND p.account_scope = ? AND p.query_sha256 = ?
        """,
        (source, account_scope, query_sha256),
    ).fetchone()

    landing_pages = connection.execute(
        """
        SELECT COUNT(*) AS page_count,
               COALESCE(SUM(l.row_count), 0) AS record_count,
               COALESCE(SUM(l.validated_count), 0) AS validated_count,
               COALESCE(SUM(l.quarantined_count), 0) AS quarantined_count
        FROM wb_collection_pages p
        JOIN wb_source_landing_pages l
          ON l.page_sha256 = p.page_sha256
         AND l.account_scope = p.account_scope
         AND l.source = p.source
        WHERE p.source = ? AND p.account_scope = ? AND p.query_sha256 = ?
        """,
        (source, account_scope, query_sha256),
    ).fetchone()

    rows = connection.execute(
        """
        SELECT COUNT(*) AS row_count,
               COALESCE(SUM(
                   CASE WHEN r.validation_state = 'validated' THEN 1 ELSE 0 END
               ), 0) AS validated_count,
               COALESCE(SUM(
                   CASE WHEN r.validation_state = 'quarantined' THEN 1 ELSE 0 END
               ), 0) AS quarantined_count,
               COUNT(DISTINCT CASE
                   WHEN r.validation_state = 'validated' THEN r.nm_id
               END) AS product_count,
               COUNT(DISTINCT CASE
                   WHEN r.validation_state = 'validated' THEN r.chrt_id
               END) AS variant_count,
               COUNT(DISTINCT CASE
                   WHEN r.validation_state = 'validated' THEN r.warehouse_id
               END) AS warehouse_count,
               COUNT(DISTINCT CASE
                   WHEN r.validation_state = 'validated'
                   THEN r.nm_id || '|' || r.chrt_id || '|' || r.warehouse_id
               END) AS unique_item_warehouse_count,
               COALESCE(SUM(
                   CASE WHEN r.validation_state = 'validated'
                        THEN r.source_quantity ELSE 0 END
               ), 0) AS validated_quantity_subtotal,
               COALESCE(SUM(
                   CASE WHEN r.validation_state = 'validated'
                             AND r.source_quantity IS NULL
                        THEN 1 ELSE 0 END
               ), 0) AS missing_validated_quantity_count,
               COALESCE(SUM(
                   CASE WHEN r.validation_state = 'validated'
                             AND r.in_way_to_client IS NULL
                        THEN 1 ELSE 0 END
               ), 0) AS missing_in_way_to_client_count,
               COALESCE(SUM(
                   CASE WHEN r.validation_state = 'validated'
                             AND r.in_way_from_client IS NULL
                        THEN 1 ELSE 0 END
               ), 0) AS missing_in_way_from_client_count,
               COALESCE(SUM(
                   CASE WHEN r.validation_state = 'validated'
                        THEN r.in_way_to_client ELSE 0 END
               ), 0) AS in_way_to_client_subtotal,
               COALESCE(SUM(
                   CASE WHEN r.validation_state = 'validated'
                        THEN r.in_way_from_client ELSE 0 END
               ), 0) AS in_way_from_client_subtotal
        FROM wb_collection_pages p
        JOIN wb_source_landing_rows r
          ON r.page_sha256 = p.page_sha256
         AND r.account_scope = p.account_scope
         AND r.source = p.source
        WHERE p.source = ? AND p.account_scope = ? AND p.query_sha256 = ?
        """,
        (source, account_scope, query_sha256),
    ).fetchone()

    result.update(
        {
            "page_count": int(journal["page_count"] or 0),
            "landing_page_count": int(landing_pages["page_count"] or 0),
            "row_count": int(rows["row_count"] or 0),
            "validated_count": int(rows["validated_count"] or 0),
            "quarantined_count": int(rows["quarantined_count"] or 0),
            "distinct_product_count": int(rows["product_count"] or 0),
            "distinct_variant_count": int(rows["variant_count"] or 0),
            "distinct_warehouse_count": int(rows["warehouse_count"] or 0),
            "duplicate_row_count": max(
                0,
                int(rows["validated_count"] or 0)
                - int(rows["unique_item_warehouse_count"] or 0),
            ),
            "validated_quantity_subtotal": int(
                rows["validated_quantity_subtotal"] or 0
            ),
            "observed_from": journal["observed_from"],
            "observed_to": journal["observed_to"],
        }
    )

    journal_matches_cursor = (
        int(journal["page_count"] or 0) == int(selected["page_count"] or 0)
        and int(journal["record_count"] or 0) == int(selected["record_count"] or 0)
    )
    raw_matches_journal = (
        int(raw["page_count"] or 0) == int(journal["page_count"] or 0)
        and int(raw["record_count"] or 0) == int(journal["record_count"] or 0)
        and int(raw["row_count_mismatches"] or 0) == 0
    )
    landing_matches_journal = (
        int(landing_pages["page_count"] or 0) == int(journal["page_count"] or 0)
        and int(landing_pages["record_count"] or 0) == int(journal["record_count"] or 0)
        and int(landing_pages["validated_count"] or 0)
        + int(landing_pages["quarantined_count"] or 0)
        == int(landing_pages["record_count"] or 0)
    )
    landing_matches_rows = (
        int(rows["row_count"] or 0) == int(landing_pages["record_count"] or 0)
        and int(rows["validated_count"] or 0)
        == int(landing_pages["validated_count"] or 0)
        and int(rows["quarantined_count"] or 0)
        == int(landing_pages["quarantined_count"] or 0)
    )
    if not (
        journal_matches_cursor
        and raw_matches_journal
        and landing_matches_journal
        and landing_matches_rows
        and int(rows["missing_validated_quantity_count"] or 0) == 0
    ):
        result["status"] = "integrity_mismatch"
        return result

    if result["quarantined_count"]:
        result["status"] = "quarantined_rows"
        return result

    if result["duplicate_row_count"]:
        result["status"] = "duplicate_rows"
        return result

    if result["using_previous_complete_run"]:
        result["status"] = "previous_complete_available"
        return result

    result["quantity_total"] = result["validated_quantity_subtotal"]
    if source == WB_STOCK_SOURCE:
        transit_is_complete = (
            int(rows["missing_in_way_to_client_count"] or 0) == 0
            and int(rows["missing_in_way_from_client_count"] or 0) == 0
        )
        result["transit_metrics_complete"] = transit_is_complete
        if transit_is_complete:
            result["in_way_to_client_total"] = int(
                rows["in_way_to_client_subtotal"] or 0
            )
            result["in_way_from_client_total"] = int(
                rows["in_way_from_client_subtotal"] or 0
            )
    return result


def get_source_stock_summary(
    db_path: str | Path | None = None, *, account_scope: str
) -> dict[str, Any]:
    """Aggregate the latest complete stock collection without exposing source rows.

    A total is published only when cursor, raw-page, typed-landing and row counts
    agree, all rows validate, no duplicate item/warehouse keys are found, and no
    newer incomplete query supersedes the completed collection. Offset-based WB
    stock collection is still not an atomic inventory snapshot.
    """
    if not isinstance(account_scope, str) or not ACCOUNT_SCOPE_RE.fullmatch(
        account_scope.strip()
    ):
        raise ValueError("account_scope must be a non-secret alias (1-64 safe characters)")
    account_scope = account_scope.strip()
    init_db(db_path)

    with connect(db_path) as connection:
        tables = _existing_tables(connection)
        if "wb_collection_cursors" not in tables:
            return {
                "account_scope": account_scope,
                "sources": [
                    _empty_source_summary(source, "not_collected")
                    for source in STOCK_SOURCES
                ],
            }
        if not _REQUIRED_TABLES.issubset(tables):
            return {
                "account_scope": account_scope,
                "sources": [
                    _empty_source_summary(source, "typed_landing_missing")
                    for source in STOCK_SOURCES
                ],
            }
        return {
            "account_scope": account_scope,
            "sources": [
                _summarize_source(connection, source, account_scope)
                for source in STOCK_SOURCES
            ],
        }
