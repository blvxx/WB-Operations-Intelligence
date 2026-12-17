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
from wbops.db import DEFAULT_DB_PATH, get_summary, init_db
from wbops.demo import load_demo
from wbops.ingest import load_dataset, read_csv_bundle
from wbops.providers.wildberries import WildberriesAPIError, WildberriesClient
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
    subparsers.add_parser("status", help="Show dataset and source-staging summary")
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


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.command in {"wb-orders", "wb-sales", "wb-stocks", "seller-stocks"}:
        try:
            _fetch_wildberries(args)
        except (ValueError, WildberriesAPIError) as exc:
            parser.error(str(exc))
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
            result = stage_wb_export(args.input, args.db)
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

    db_path = Path(args.db)
    init_db(db_path)
    if args.command == "demo":
        result = load_demo(str(db_path))
    elif args.command == "ingest":
        data, manifest = read_csv_bundle(args.directory)
        result = load_dataset(data, manifest, db_path)
    elif args.command == "status":
        result = get_summary(db_path)
        result["api_staging"] = get_staging_summary(db_path)
    elif args.command == "reconcile":
        result = get_reconciliation(db_path)
    else:
        result = get_stock_risks(db_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
