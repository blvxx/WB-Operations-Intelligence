"""Bounded, value-free inspection of raw provider field drift."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from wbops.db import connect, init_db
from wbops.staging import ALLOWED_SOURCES

# Keep these documented field names synchronized with field_rules in the
# machine-readable normalization contract. Pseudo-rules (for example
# saleID_prefix) are intentionally excluded because they are not payload keys.
DOCUMENTED_FIELDS: dict[str, frozenset[str]] = {
    "wildberries_statistics_orders": frozenset({
        "srid", "date", "lastChangeDate", "supplierArticle", "nmId",
        "warehouseName", "warehouseType", "isCancel", "totalPrice",
        "finishedPrice", "priceWithDisc",
    }),
    "wildberries_statistics_sales": frozenset({
        "srid", "saleID", "date", "lastChangeDate", "supplierArticle",
        "nmId", "warehouseName", "totalPrice", "forPay", "priceWithDisc",
    }),
    "wildberries_analytics_wb_warehouses": frozenset({
        "nmId", "chrtId", "warehouseId", "warehouseName", "regionName",
        "quantity", "inWayToClient", "inWayFromClient",
    }),
    "wildberries_analytics_seller_warehouses": frozenset({
        "nmId", "chrtId", "warehouseId", "warehouseName", "regionName",
        "quantity",
    }),
    "wildberries_analytics_order_feed": frozenset({
        "nmId", "chrtId", "srid", "createdAt", "updatedAt", "status",
        "cancelType", "warehouseName", "warehouseRegion", "isMp",
        "destinationCity", "destinationDistrict", "sellerPrice", "isB2b",
    }),
}


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    return "unknown"


def get_schema_drift(
    db_path: str | Path | None = None,
    *,
    source: str | None = None,
    page_limit: int = 50,
    records_per_page: int = 5000,
) -> dict[str, Any]:
    """Summarize documented, unobserved, unknown and type-varying fields.

    Only field names and JSON types/counts are returned. Raw values, identifiers
    and complete provider payloads are never exposed. Sampling is bounded per
    page so a large local staging database cannot trigger an unbounded scan.
    """
    if source is not None and (not isinstance(source, str) or source not in ALLOWED_SOURCES):
        raise ValueError(f"Unsupported Wildberries source: {source!r}")
    if (
        isinstance(page_limit, bool)
        or not isinstance(page_limit, int)
        or not 1 <= page_limit <= 500
    ):
        raise ValueError("page_limit must be an integer between 1 and 500")
    if (
        isinstance(records_per_page, bool)
        or not isinstance(records_per_page, int)
        or not 1 <= records_per_page <= 250_000
    ):
        raise ValueError("records_per_page must be an integer between 1 and 250000")

    init_db(db_path)
    requested_sources = [source] if source else sorted(ALLOWED_SOURCES)
    reports: list[dict[str, Any]] = []

    with connect(db_path) as connection:
        for provider_source in requested_sources:
            total_pages = int(connection.execute(
                "SELECT COUNT(*) FROM api_staging_pages WHERE source = ?",
                (provider_source,),
            ).fetchone()[0])
            rows = connection.execute(
                """
                SELECT row_count, payload_json
                FROM api_staging_pages
                WHERE source = ?
                ORDER BY fetched_at DESC, imported_at DESC, page_sha256 ASC
                LIMIT ?
                """,
                (provider_source, page_limit),
            ).fetchall()

            field_records: Counter[str] = Counter()
            field_pages: Counter[str] = Counter()
            field_types: dict[str, Counter[str]] = defaultdict(Counter)
            sampled_records = 0
            records_in_scanned_pages = 0
            invalid_pages = 0

            for row in rows:
                records_in_scanned_pages += int(row["row_count"])
                try:
                    payload = json.loads(row["payload_json"])
                    items = payload.get("items") if isinstance(payload, dict) else None
                    if not isinstance(items, list):
                        invalid_pages += 1
                        continue
                except (TypeError, json.JSONDecodeError):
                    invalid_pages += 1
                    continue

                sample = items[:records_per_page]
                sampled_records += len(sample)
                page_fields: set[str] = set()
                for item in sample:
                    if not isinstance(item, dict):
                        continue
                    for field_name, value in item.items():
                        key = str(field_name)
                        page_fields.add(key)
                        field_records[key] += 1
                        field_types[key][_json_type(value)] += 1
                for key in page_fields:
                    field_pages[key] += 1

            # Summarize field names and types only; raw values are never retained.
            documented = DOCUMENTED_FIELDS[provider_source]
            observed = set(field_records)
            unknown_fields = sorted(observed - documented)
            unobserved_documented = sorted(documented - observed)
            fields: dict[str, Any] = {}
            type_variations: dict[str, list[str]] = {}
            for key in sorted(documented | observed):
                types = dict(sorted(field_types[key].items()))
                non_null_types = sorted(kind for kind, count in types.items() if count and kind != "null")
                if len(non_null_types) > 1:
                    type_variations[key] = non_null_types
                fields[key] = {
                    "documented": key in documented,
                    "records_with_field": int(field_records[key]),
                    "pages_with_field": int(field_pages[key]),
                    "type_counts": types,
                    "coverage_percent": (
                        round(field_records[key] * 100.0 / sampled_records, 1)
                        if sampled_records else None
                    ),
                }

            sampling_complete = (
                total_pages > 0
                and len(rows) == total_pages
                and sampled_records == records_in_scanned_pages
                and invalid_pages == 0
            )
            if not total_pages:
                status = "no_data"
            elif unknown_fields or type_variations or invalid_pages:
                status = "review_required"
            elif not sampling_complete:
                status = "sampling_incomplete"
            else:
                status = "no_unrecognized_fields"

            reports.append({
                "source": provider_source,
                "status": status,
                "total_staged_pages": total_pages,
                "scanned_pages": len(rows),
                "page_limit": page_limit,
                "records_in_scanned_pages": records_in_scanned_pages,
                "sampled_records": sampled_records,
                "records_per_page_limit": records_per_page,
                "sampling_complete": sampling_complete,
                "invalid_page_count": invalid_pages,
                "unknown_fields": unknown_fields,
                "documented_fields_not_observed": unobserved_documented,
                "type_variations": type_variations,
                "fields": fields,
                "note": (
                    "Field absence is observational only; it is not treated as a missing-required-field "
                    "error. Unknown fields remain preserved in raw staging and are never normalized "
                    "automatically."
                ),
            })

    return {
        "source_filter": source,
        "page_limit_per_source": page_limit,
        "records_per_page_limit": records_per_page,
        "sources": reports,
    }
