"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from wbops.analytics import get_reconciliation, get_stock_risks
from wbops.db import DEFAULT_DB_PATH, get_summary, init_db
from wbops.demo import load_demo
from wbops.ingest import load_dataset, read_csv_bundle


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wbops",
        description="Local-first marketplace operations analytics",
    )
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite database path")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("demo", help="Load deterministic synthetic demo data")
    ingest_parser = subparsers.add_parser("ingest", help="Import a normalized CSV bundle")
    ingest_parser.add_argument("--directory", required=True, help="Directory containing the five CSV files")
    subparsers.add_parser("status", help="Show dataset and KPI summary")
    subparsers.add_parser("reconcile", help="Reconcile opening stock, movements and closing stock")
    subparsers.add_parser("risks", help="Show stock coverage risks")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    db_path = Path(args.db)
    init_db(db_path)
    if args.command == "demo":
        result = load_demo(str(db_path))
    elif args.command == "ingest":
        data, manifest = read_csv_bundle(args.directory)
        result = load_dataset(data, manifest, db_path)
    elif args.command == "status":
        result = get_summary(db_path)
    elif args.command == "reconcile":
        result = get_reconciliation(db_path)
    else:
        result = get_stock_risks(db_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
