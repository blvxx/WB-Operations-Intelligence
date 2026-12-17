"""Dataset validation and transactional CSV/JSON ingestion."""

from __future__ import annotations

import csv
import json
import math
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from wbops.db import connect, init_db

TABLES = ("products", "sales", "orders", "stock_snapshots", "inventory_movements")
MOVEMENT_TYPES = {"receipt", "sale", "return", "transfer_in", "transfer_out", "writeoff"}
ORDER_STATUSES = {"new", "processing", "delivered", "cancelled", "returned"}


def _require(row: dict[str, Any], fields: tuple[str, ...], label: str) -> None:
    missing = [field for field in fields if row.get(field) in (None, "")]
    if missing:
        raise ValueError(f"{label}: missing required fields: {', '.join(missing)}")


def _positive_int(value: Any, label: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}: expected an integer") from exc
    if parsed <= 0:
        raise ValueError(f"{label}: must be greater than zero")
    return parsed


def _nonnegative_int(value: Any, label: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}: expected an integer") from exc
    if parsed < 0:
        raise ValueError(f"{label}: cannot be negative")
    return parsed


def _amount(value: Any, label: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}: expected a number") from exc
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"{label}: must be a finite non-negative number")
    return round(parsed, 2)


def _valid_date(value: Any, label: str, date_only: bool = False) -> str:
    text = str(value)
    try:
        if date_only:
            date.fromisoformat(text)
        else:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        kind = "YYYY-MM-DD" if date_only else "ISO-8601 datetime"
        raise ValueError(f"{label}: expected {kind}, got {text!r}") from exc
    return text


def validate_dataset(data: dict[str, list[dict[str, Any]]]) -> None:
    for table in TABLES:
        if table not in data or not isinstance(data[table], list):
            raise ValueError(f"Dataset must contain a list named {table!r}")
    if not data["products"]:
        raise ValueError("Dataset must contain at least one product")

    skus: set[str] = set()
    for row in data["products"]:
        _require(row, ("sku", "name", "category"), "products row")
        if row["sku"] in skus:
            raise ValueError(f"Duplicate product SKU: {row['sku']}")
        skus.add(str(row["sku"]))

    for row in data["sales"]:
        _require(row, ("record_id", "occurred_at", "sku", "warehouse", "operation", "quantity", "amount"), "sales row")
        if str(row["sku"]) not in skus:
            raise ValueError(f"Unknown SKU in sales: {row['sku']}")
        if row["operation"] not in {"sale", "return"}:
            raise ValueError(f"Unsupported sales operation: {row['operation']}")
        _valid_date(row["occurred_at"], "sales.occurred_at")
        _positive_int(row["quantity"], "sales.quantity")
        _amount(row["amount"], "sales.amount")

    for row in data["orders"]:
        _require(row, ("order_id", "created_at", "sku", "warehouse", "quantity", "unit_price", "status"), "orders row")
        if str(row["sku"]) not in skus:
            raise ValueError(f"Unknown SKU in orders: {row['sku']}")
        if row["status"] not in ORDER_STATUSES:
            raise ValueError(f"Unsupported order status: {row['status']}")
        _valid_date(row["created_at"], "orders.created_at")
        _positive_int(row["quantity"], "orders.quantity")
        _amount(row["unit_price"], "orders.unit_price")

    for row in data["stock_snapshots"]:
        _require(row, ("sku", "warehouse", "snapshot_date", "on_hand"), "stock_snapshots row")
        if str(row["sku"]) not in skus:
            raise ValueError(f"Unknown SKU in stock_snapshots: {row['sku']}")
        _valid_date(row["snapshot_date"], "stock_snapshots.snapshot_date", date_only=True)
        for field in ("on_hand", "reserved", "in_way_to_client", "in_way_from_client"):
            _nonnegative_int(row.get(field, 0), f"stock_snapshots.{field}")

    for row in data["inventory_movements"]:
        _require(row, ("movement_id", "occurred_at", "sku", "warehouse", "movement_type", "quantity"), "inventory_movements row")
        if str(row["sku"]) not in skus:
            raise ValueError(f"Unknown SKU in inventory_movements: {row['sku']}")
        if row["movement_type"] not in MOVEMENT_TYPES:
            raise ValueError(f"Unsupported movement type: {row['movement_type']}")
        _valid_date(row["occurred_at"], "inventory_movements.occurred_at")
        _positive_int(row["quantity"], "inventory_movements.quantity")


def load_dataset(
    data: dict[str, list[dict[str, Any]]],
    manifest: dict[str, Any] | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    validate_dataset(data)
    init_db(db_path)
    metadata = manifest or {}
    movement_completeness = metadata.get("inventory_movements_complete", False)
    if not isinstance(movement_completeness, bool):
        raise ValueError("manifest.inventory_movements_complete must be a JSON boolean")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    values = {
        "source_kind": str(metadata.get("source_kind", "csv")),
        "source_label": str(metadata.get("source_label", "Imported CSV dataset")),
        "inventory_movements_complete": str(movement_completeness).lower(),
        "loaded_at": now,
    }
    with connect(db_path) as connection:
        for table in ("sales", "orders", "stock_snapshots", "inventory_movements", "products", "dataset_meta"):
            connection.execute(f"DELETE FROM {table}")
        connection.executemany(
            "INSERT INTO products (sku, name, category) VALUES (:sku, :name, :category)",
            data["products"],
        )
        connection.executemany(
            """INSERT INTO sales (record_id, occurred_at, sku, warehouse, operation, quantity, amount)
               VALUES (:record_id, :occurred_at, :sku, :warehouse, :operation, :quantity, :amount)""",
            data["sales"],
        )
        connection.executemany(
            """INSERT INTO orders (order_id, created_at, sku, warehouse, quantity, unit_price, status)
               VALUES (:order_id, :created_at, :sku, :warehouse, :quantity, :unit_price, :status)""",
            data["orders"],
        )
        connection.executemany(
            """INSERT INTO stock_snapshots
               (sku, warehouse, snapshot_date, on_hand, reserved, in_way_to_client, in_way_from_client)
               VALUES (:sku, :warehouse, :snapshot_date, :on_hand, :reserved, :in_way_to_client, :in_way_from_client)""",
            [
                {
                    "sku": row["sku"],
                    "warehouse": row["warehouse"],
                    "snapshot_date": row["snapshot_date"],
                    "on_hand": int(row["on_hand"]),
                    "reserved": int(row.get("reserved", 0)),
                    "in_way_to_client": int(row.get("in_way_to_client", 0)),
                    "in_way_from_client": int(row.get("in_way_from_client", 0)),
                }
                for row in data["stock_snapshots"]
            ],
        )
        connection.executemany(
            """INSERT INTO inventory_movements
               (movement_id, occurred_at, sku, warehouse, movement_type, quantity)
               VALUES (:movement_id, :occurred_at, :sku, :warehouse, :movement_type, :quantity)""",
            data["inventory_movements"],
        )
        connection.executemany(
            "INSERT INTO dataset_meta (key, value) VALUES (?, ?)",
            list(values.items()),
        )
    return {"loaded": {table: len(data[table]) for table in TABLES}, "metadata": values}


def read_csv_bundle(directory: str | Path) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    root = Path(directory)
    if not root.is_dir():
        raise FileNotFoundError(f"CSV bundle directory does not exist: {root}")
    data: dict[str, list[dict[str, Any]]] = {}
    for table in TABLES:
        path = root / f"{table}.csv"
        if not path.is_file():
            raise FileNotFoundError(f"Required CSV file is missing: {path}")
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise ValueError(f"CSV file has no header: {path}")
            data[table] = list(reader)
    manifest_path = root / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest.json must contain a JSON object")
    else:
        manifest = {
            "source_kind": "csv",
            "source_label": f"CSV import: {root.name}",
            "inventory_movements_complete": False,
        }
    return data, manifest
