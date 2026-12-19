"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from wbops.analytics import get_reconciliation, get_stock_risks
from wbops.backup import backup_database, restore_database
from wbops.collection import collect_wildberries_pages, get_collection_summary
from wbops.collection_audit import audit_collection_integrity
from wbops.db import DEFAULT_DB_PATH, get_summary, init_db
from wbops.demo import load_demo
from wbops.identity import (
    get_identity_summary,
    register_product_identifier,
    register_warehouse_identifier,
    resolve_product_identifier,
    resolve_warehouse_identifier,
)
from wbops.ingest import load_dataset, read_csv_bundle
from wbops.providers.wildberries import WildberriesAPIError, WildberriesClient
from wbops.schema_drift import get_schema_drift
from wbops.staging import ALLOWED_SOURCES, get_staging_summary, list_staged_pages, stage_wb_export


def _write_json(payload: dict[str, Any], output: str) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    if output == "-":
        print(rendered)
        return
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(rendered + "\n", encoding="utf-8")
    print(f"Saved {payload.get('row_count', 0)} rows to {path}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wbops",
        description="Local-first marketplace operations analytics",
    )
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite database path")
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup_parser = subparsers.add_parser(
        "backup", help="Create and verify a SQLite snapshot without overwriting an existing file"
    )
    backup_parser.add_argument("--output", required=True, help="New backup file path")
    restore_parser = subparsers.add_parser(
        "restore", help="Restore a verified backup into a new database file"
    )
    restore_parser.add_argument("--input", required=True, help="Existing verified SQLite backup file")
    subparsers.add_parser("demo", help="Load deterministic synthetic demo data")
    ingest_parser = subparsers.add_parser("ingest", help="Import a normalized CSV bundle")
    ingest_parser.add_argument(
        "--directory", required=True, help="Directory containing the five CSV files"
    )
    stage_parser = subparsers.add_parser(
        "stage-wb", help="Preserve a raw Wildberries API JSON export in local SQLite staging"
    )
    stage_parser.add_argument("--input", required=True, help="JSON file written by a wb-* command")
    stage_parser.add_argument(
        "--account-scope",
        help="Required for Order Feed; enables typed Statistics/stock landing too. Use a non-secret alias such as seller-main.",
    )
    staging_parser = subparsers.add_parser(
        "staging", help="Inspect metadata for locally staged Wildberries pages"
    )
    staging_parser.add_argument(
        "--source",
        choices=sorted(ALLOWED_SOURCES),
        help="Show only pages from this Wildberries source",
    )
    staging_parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum number of pages to show (1-500; default: 100)",
    )
    audit_parser = subparsers.add_parser(
        "collection-audit",
        help="Verify collection journal, raw-page checksums, counters and cursor continuity",
    )
    audit_parser.add_argument(
        "--source", choices=sorted(ALLOWED_SOURCES),
        help="Audit only this Wildberries source",
    )
    identity_parser = subparsers.add_parser(
        "identity", help="Register, resolve and inspect external identifier crosswalks"
    )
    identity_subparsers = identity_parser.add_subparsers(
        dest="identity_action", required=True
    )
    identity_subparsers.add_parser("status", help="Show identifier registry counts")

    product_add = identity_subparsers.add_parser(
        "product-add", help="Map a seller article, WB ID, size ID or barcode to a SKU"
    )
    product_add.add_argument(
        "--identifier-type",
        choices=("supplier_article", "nm_id", "chrt_id", "barcode"),
        required=True,
    )
    product_add.add_argument("--identifier-value", required=True)
    product_add.add_argument("--sku", required=True)
    product_add.add_argument("--account-scope", required=True)
    product_add.add_argument("--source", required=True)
    product_add.add_argument("--provider", default="wildberries")
    product_add.add_argument("--observed-at")

    product_resolve = identity_subparsers.add_parser(
        "product-resolve", help="Resolve an external product ID to a canonical SKU"
    )
    product_resolve.add_argument(
        "--identifier-type",
        choices=("supplier_article", "nm_id", "chrt_id", "barcode"),
        required=True,
    )
    product_resolve.add_argument("--identifier-value", required=True)
    product_resolve.add_argument("--account-scope", required=True)
    product_resolve.add_argument("--provider", default="wildberries")

    warehouse_add = identity_subparsers.add_parser(
        "warehouse-add", help="Map a stable provider warehouse ID to a canonical warehouse"
    )
    warehouse_add.add_argument("--warehouse-type", choices=("wb", "seller"), required=True)
    warehouse_add.add_argument("--provider-warehouse-id", required=True)
    warehouse_add.add_argument("--canonical-warehouse", required=True)
    warehouse_add.add_argument("--account-scope", required=True)
    warehouse_add.add_argument("--source", required=True)
    warehouse_add.add_argument("--provider", default="wildberries")
    warehouse_add.add_argument("--display-name")
    warehouse_add.add_argument("--region-name")
    warehouse_add.add_argument("--observed-at")

    warehouse_resolve = identity_subparsers.add_parser(
        "warehouse-resolve", help="Resolve a provider warehouse ID to a canonical warehouse"
    )
    warehouse_resolve.add_argument("--warehouse-type", choices=("wb", "seller"), required=True)
    warehouse_resolve.add_argument("--provider-warehouse-id", required=True)
    warehouse_resolve.add_argument("--account-scope", required=True)
    warehouse_resolve.add_argument("--provider", default="wildberries")

    drift_parser = subparsers.add_parser(
        "schema-drift", help="Inspect observed raw WB fields against the documented provider contract"
    )
    drift_parser.add_argument(
        "--source", choices=sorted(ALLOWED_SOURCES),
        help="Inspect only this provider source",
    )
    drift_parser.add_argument(
        "--page-limit", type=int, default=50,
        help="Maximum recent pages to inspect per source (1-500; default: 50)",
    )
    drift_parser.add_argument(
        "--records-per-page", type=int, default=5000,
        help="Maximum records sampled per page (1-250000; default: 5000)",
    )

    collect_parser = subparsers.add_parser(
        "wb-collect",
        help="Collect a bounded, resumable Wildberries page walk with token-specific pacing",
    )
    collect_parser.add_argument("--source", choices=sorted({
        "wildberries_statistics_orders",
        "wildberries_statistics_sales",
        "wildberries_analytics_wb_warehouses",
        "wildberries_analytics_seller_warehouses",
        "wildberries_analytics_order_feed",
    }), required=True)
    collect_parser.add_argument("--account-scope", required=True, help="Stable non-secret account alias")
    collect_parser.add_argument(
        "--token-type",
        choices=("personal", "service", "base_with_secret", "base"),
        required=True,
        help="WB API token category; base_with_secret is distinct from plain base",
    )
    collect_parser.add_argument("--date-from", help="Statistics start/cursor date or datetime")
    collect_parser.add_argument("--flag", type=int, choices=(0, 1), default=0)
    collect_parser.add_argument("--start", help="Order Feed selectedPeriod start with timezone")
    collect_parser.add_argument("--end", help="Order Feed selectedPeriod end with timezone")
    collect_parser.add_argument("--nm-id", type=int, action="append", default=None)
    collect_parser.add_argument("--subject-id", type=int, action="append", default=None)
    collect_parser.add_argument("--brand-name", action="append", default=None)
    collect_parser.add_argument("--tag-id", type=int, action="append", default=None)
    collect_parser.add_argument("--limit", type=int, help="Rows per page (defaults by source)")
    collect_parser.add_argument(
        "--max-pages", type=int, default=10,
        help="Maximum pages in this invocation (1-500); rerun to resume",
    )
    collect_parser.add_argument(
        "--restart", action="store_true",
        help="Start this same source/account/query from its initial cursor",
    )

    subparsers.add_parser("status", help="Show dataset, source-staging, collection and identity summary")
    subparsers.add_parser(
        "reconcile", help="Reconcile opening stock, movements and closing stock"
    )
    subparsers.add_parser("risks", help="Show stock coverage risks")

    for name, description in (
        ("wb-orders", "Fetch one page of Wildberries operational orders"),
        ("wb-sales", "Fetch one page of Wildberries operational sales and returns"),
    ):
        command = subparsers.add_parser(name, help=description)
        command.add_argument(
            "--date-from",
            required=True,
            help="RFC3339 cursor or date (time is interpreted by WB as Moscow UTC+3)",
        )
        command.add_argument(
            "--flag",
            type=int,
            choices=(0, 1),
            default=0,
            help="0: lastChangeDate cursor; 1: filter by order/sale date",
        )
        command.add_argument(
            "--output",
            default="-",
            help="JSON output path; defaults to stdout. Treat order exports as sensitive.",
        )

    order_feed_parser = subparsers.add_parser(
        "wb-order-feed",
        help="Fetch one snapshot-consistent page from the current Wildberries Order Feed",
    )
    order_feed_parser.add_argument("--start", required=True, help="Period start with timezone offset")
    order_feed_parser.add_argument("--end", required=True, help="Period end with the same timezone offset")
    order_feed_parser.add_argument("--offset", type=int, default=0)
    order_feed_parser.add_argument("--limit", type=int, default=50, help="Page size (1-10000)")
    order_feed_parser.add_argument(
        "--snapshot-time",
        help="Exact snapshotTime returned by the first page; required for offset > 0",
    )
    order_feed_parser.add_argument("--nm-id", type=int, action="append", default=None)
    order_feed_parser.add_argument("--subject-id", type=int, action="append", default=None)
    order_feed_parser.add_argument("--brand-name", action="append", default=None)
    order_feed_parser.add_argument("--tag-id", type=int, action="append", default=None)
    order_feed_parser.add_argument(
        "--output", default="-", help="Sensitive raw JSON output path; defaults to stdout"
    )

    for name, description in (
        ("wb-stocks", "Fetch one page of current inventory at WB warehouses"),
        ("seller-stocks", "Fetch one page of current inventory at seller warehouses"),
    ):
        command = subparsers.add_parser(name, help=description)
        command.add_argument(
            "--nm-id",
            type=int,
            action="append",
            default=None,
            help="Optional WB item ID filter; repeat for multiple IDs (maximum 1000)",
        )
        command.add_argument("--limit", type=int, default=250000)
        command.add_argument("--offset", type=int, default=0)
        command.add_argument(
            "--output",
            default="-",
            help="JSON output path; defaults to stdout",
        )
    return parser


def _fetch_wildberries(args: argparse.Namespace) -> None:
    with WildberriesClient() as client:
        if args.command == "wb-orders":
            page = client.fetch_orders_page(args.date_from, flag=args.flag)
            result = {
                "source": "wildberries_statistics_orders",
                "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "request": {"dateFrom": args.date_from, "flag": args.flag},
                "row_count": len(page.items),
                "next_date_from": page.next_date_from,
                "items": page.items,
                "note": "Preliminary operational data; do not use as final accounting totals.",
            }
        elif args.command == "wb-sales":
            page = client.fetch_sales_page(args.date_from, flag=args.flag)
            result = {
                "source": "wildberries_statistics_sales",
                "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "request": {"dateFrom": args.date_from, "flag": args.flag},
                "row_count": len(page.items),
                "next_date_from": page.next_date_from,
                "items": page.items,
                "note": "Preliminary operational data; use itemized realization reports for finance.",
            }
        elif args.command == "wb-order-feed":
            page = client.fetch_order_feed_page(
                args.start,
                args.end,
                offset=args.offset,
                limit=args.limit,
                snapshot_time=args.snapshot_time,
                nm_ids=args.nm_id,
                subject_ids=args.subject_id,
                brand_names=args.brand_name,
                tag_ids=args.tag_id,
            )
            result = {
                "source": "wildberries_analytics_order_feed",
                "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "request": page.request,
                "row_count": len(page.items),
                "snapshot_time": page.snapshot_time,
                "currency": page.currency,
                "next_offset": page.next_offset,
                "items": page.items,
                "note": (
                    "Order Feed raw status records. Continue with the same snapshot_time "
                    "until an empty orders page is returned; rows are not normalized."
                ),
            }
        else:
            is_seller = args.command == "seller-stocks"
            page = (
                client.fetch_seller_stocks_page(
                    nm_ids=args.nm_id, limit=args.limit, offset=args.offset
                )
                if is_seller
                else client.fetch_wb_stocks_page(
                    nm_ids=args.nm_id, limit=args.limit, offset=args.offset
                )
            )
            result = {
                "source": (
                    "wildberries_analytics_seller_warehouses"
                    if is_seller
                    else "wildberries_analytics_wb_warehouses"
                ),
                "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "request": {
                    "nmIds": args.nm_id or [],
                    "limit": args.limit,
                    "offset": args.offset,
                },
                "row_count": len(page.items),
                "next_offset": page.next_offset,
                "items": page.items,
                "note": (
                    "Current-day Stocks Report. quantity and transit fields are kept as "
                    "reported; they are not converted into physical on-hand stock."
                ),
            }
    _write_json(result, args.output)


def _run_identity_command(args: argparse.Namespace, db_path: Path) -> dict[str, Any]:
    if args.identity_action == "status":
        return get_identity_summary(db_path)
    if args.identity_action == "product-add":
        return register_product_identifier(
            args.identifier_type,
            args.identifier_value,
            args.sku,
            account_scope=args.account_scope,
            source=args.source,
            provider=args.provider,
            observed_at=args.observed_at,
            db_path=db_path,
        )
    if args.identity_action == "product-resolve":
        sku = resolve_product_identifier(
            args.identifier_type,
            args.identifier_value,
            account_scope=args.account_scope,
            provider=args.provider,
            db_path=db_path,
        )
        return {"resolved": sku is not None, "sku": sku}
    if args.identity_action == "warehouse-add":
        return register_warehouse_identifier(
            args.warehouse_type,
            args.provider_warehouse_id,
            args.canonical_warehouse,
            account_scope=args.account_scope,
            source=args.source,
            provider=args.provider,
            display_name=args.display_name,
            region_name=args.region_name,
            observed_at=args.observed_at,
            db_path=db_path,
        )
    if args.identity_action == "warehouse-resolve":
        warehouse = resolve_warehouse_identifier(
            args.warehouse_type,
            args.provider_warehouse_id,
            account_scope=args.account_scope,
            provider=args.provider,
            db_path=db_path,
        )
        return {"resolved": warehouse is not None, "canonical_warehouse": warehouse}
    raise ValueError(f"Unsupported identity action: {args.identity_action}")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.command in {"wb-orders", "wb-sales", "wb-order-feed", "wb-stocks", "seller-stocks"}:
        try:
            _fetch_wildberries(args)
        except (ValueError, WildberriesAPIError) as exc:
            parser.error(str(exc))
        return

    if args.command == "wb-collect":
        default_limit = (
            50 if args.source == "wildberries_analytics_order_feed" else 250000
        )
        try:
            with WildberriesClient() as client:
                result = collect_wildberries_pages(
                    client,
                    source=args.source,
                    account_scope=args.account_scope,
                    token_type=args.token_type,
                    db_path=args.db,
                    max_pages=args.max_pages,
                    restart=args.restart,
                    date_from=args.date_from,
                    flag=args.flag,
                    start=args.start,
                    end=args.end,
                    nm_ids=args.nm_id,
                    limit=args.limit if args.limit is not None else default_limit,
                    subject_ids=args.subject_id,
                    brand_names=args.brand_name,
                    tag_ids=args.tag_id,
                )
        except (FileNotFoundError, OSError, ValueError, WildberriesAPIError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    if args.command == "backup":
        try:
            result = backup_database(args.db, args.output)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    if args.command == "restore":
        try:
            result = restore_database(args.input, args.db)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    if args.command == "stage-wb":
        try:
            result = stage_wb_export(args.input, args.db, account_scope=args.account_scope)
        except (FileNotFoundError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    if args.command == "staging":
        try:
            result = list_staged_pages(args.db, source=args.source, limit=args.limit)
        except ValueError as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    if args.command == "collection-audit":
        try:
            result = audit_collection_integrity(args.db, source=args.source)
        except ValueError as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    db_path = Path(args.db)
    init_db(db_path)
    if args.command == "identity":
        try:
            result = _run_identity_command(args, db_path)
        except ValueError as exc:
            parser.error(str(exc))
    elif args.command == "schema-drift":
        try:
            result = get_schema_drift(
                db_path,
                source=args.source,
                page_limit=args.page_limit,
                records_per_page=args.records_per_page,
            )
        except ValueError as exc:
            parser.error(str(exc))
    elif args.command == "demo":
        result = load_demo(str(db_path))
    elif args.command == "ingest":
        data, manifest = read_csv_bundle(args.directory)
        result = load_dataset(data, manifest, db_path)
    elif args.command == "status":
        result = get_summary(db_path)
        result["api_staging"] = get_staging_summary(db_path)
        result["collection"] = get_collection_summary(db_path)
        result["collection_audit"] = audit_collection_integrity(db_path)
        result["identity_registry"] = get_identity_summary(db_path)
    elif args.command == "reconcile":
        result = get_reconciliation(db_path)
    else:
        result = get_stock_risks(db_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
