"""Read-only status summary for canonical data and raw provider staging."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from wbops.db import connect, get_meta, init_db
from wbops.collection import get_collection_summary
from wbops.identity import get_identity_summary
from wbops.staging import ALLOWED_SOURCES, get_staging_summary

CANONICAL_TABLES = (
    "products",
    "sales",
    "orders",
    "stock_snapshots",
    "inventory_movements",
)
SOURCE_LABELS = {
    "wildberries_statistics_orders": "WB Statistics · orders (legacy)",
    "wildberries_statistics_sales": "WB Statistics · sales and returns (legacy)",
    "wildberries_analytics_wb_warehouses": "WB Analytics · WB warehouses",
    "wildberries_analytics_seller_warehouses": "WB Analytics · seller warehouses",
    "wildberries_analytics_order_feed": "WB Analytics · Order Feed",
}


def get_source_status(db_path: str | Path | None = None) -> dict[str, Any]:
    """Describe data origin and normalization state without exposing raw records.

    Canonical CSV/demo rows and raw API staging are intentionally reported as
    separate layers. A canonical dataset is never assumed to originate from a
    staged API page because no provider normalizer exists yet.
    """
    init_db(db_path)
    with connect(db_path) as connection:
        counts = {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in CANONICAL_TABLES
        }

    metadata = get_meta(db_path)
    canonical_row_count = sum(counts.values())
    source_kind = metadata.get("source_kind", "empty")
    if canonical_row_count == 0:
        canonical_status = "missing"
        origin = "missing"
    else:
        canonical_status = "normalized"
        if source_kind == "synthetic_demo":
            origin = "synthetic_demo"
        elif source_kind == "csv":
            origin = "csv_import"
        else:
            origin = "other_import"

    staging = get_staging_summary(db_path)
    staged_by_source = {
        row["source"]: row for row in staging.get("by_source", [])
    }
    landing = staging.get("order_feed_landing", {
        "status": "not_landed",
        "snapshot_count": 0,
        "record_count": 0,
        "validated_count": 0,
        "quarantined_count": 0,
        "last_fetched_at": None,
    })
    typed_landings = dict(staging.get("typed_source_landings", {}))
    typed_landings["wildberries_analytics_order_feed"] = {
        "status": "typed_source_landing" if landing["snapshot_count"] else "not_landed",
        "page_count": int(landing["snapshot_count"]),
        "record_count": int(landing["record_count"]),
        "validated_count": int(landing["validated_count"]),
        "quarantined_count": int(landing["quarantined_count"]),
        "last_fetched_at": landing["last_fetched_at"],
    }
    sources = []
    for source in sorted(ALLOWED_SOURCES):
        staged = staged_by_source.get(source, {})
        page_count = int(staged.get("page_count", 0))
        typed = typed_landings.get(source, {
            "status": "not_landed",
            "page_count": 0,
            "record_count": 0,
            "validated_count": 0,
            "quarantined_count": 0,
            "last_fetched_at": None,
        })
        typed_active = int(typed["page_count"]) > 0
        sources.append(
            {
                "source": source,
                "label": SOURCE_LABELS.get(source, source),
                "status": (
                    "typed_source_landing"
                    if typed_active
                    else "staged_not_normalized" if page_count else "not_staged"
                ),
                "page_count": page_count,
                "record_count": int(staged.get("record_count", 0)),
                "last_fetched_at": staged.get("last_fetched_at"),
                "landing_snapshot_count": (
                    int(landing["snapshot_count"])
                    if source == "wildberries_analytics_order_feed" else 0
                ),
                "landing_page_count": int(typed["page_count"]),
                "landing_record_count": int(typed["record_count"]),
                "landing_validated_count": int(typed["validated_count"]),
                "landing_quarantined_count": int(typed["quarantined_count"]),
                "landing_last_fetched_at": typed["last_fetched_at"],
            }
        )
    landing_sources = [
        source for source, item in typed_landings.items()
        if int(item["page_count"]) > 0
    ]

    return {
        "canonical_dataset": {
            "status": canonical_status,
            "origin": origin,
            "source_kind": source_kind if canonical_row_count else "empty",
            "source_label": metadata.get("source_label") if canonical_row_count else None,
            "loaded_at": metadata.get("loaded_at") if canonical_row_count else None,
            "row_count": canonical_row_count,
            "table_counts": counts,
            "inventory_movements_complete": (
                metadata.get("inventory_movements_complete", "false").lower() == "true"
            ),
        },
        "raw_api_staging": {
            "status": "staged_not_normalized" if staging["page_count"] else "not_staged",
            "page_count": int(staging["page_count"]),
            "record_count": int(staging["record_count"]),
            "last_fetched_at": staging["last_fetched_at"],
            "sources": sources,
            "order_feed_landing": landing,
            "typed_source_landings": typed_landings,
        },
        "identity_registry": get_identity_summary(db_path),
        "collection": get_collection_summary(db_path),
        "normalization": {
            "contract_version": "1.0.0",
            "canonical_model_version": "2",
            "contract_state": "documented",
            "implementation_state": "not_implemented",
            "source_landing_state": "partial" if landing_sources else "not_started",
            "source_landing_sources": sorted(landing_sources),
            "normalized_provider_rows": 0,
        },
    }
