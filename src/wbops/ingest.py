"""Dataset validation and transactional CSV/JSON ingestion."""

from __future__ import annotations

import csv
import json
import math
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from wbops.db import connect, init_db

TABLES = ("products", "sales", "orders", "stock_snapshots", "inventory_movements")
MOVEMENT_TYPES = {"receipt", "sale", "return", "transfer_in", "transfer_out", "writeoff"}
ORDER_STATUSES = {"new", "processing", "delivered", "cancelled", "returned"}


def _require(row: dict[str, Any], fields: tuple[str, ...], label: str) -> None:
    if not isinstance(row, dict):
        raise ValueError(f"{label}: expected an object")
    missing = [
        field for field in fields
        if row.get(field) is None
        or (isinstance(row.get(field), str) and not row[field].strip())
    ]
    if missing:
        raise ValueError(f"{label}: missing required fields: {', '.join(missing)}")


def _integer(value: Any, label: str) -> int:
    """Parse an exact integer without silently truncating floats or accepting booleans."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label}: expected an integer")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{label}: expected an integer") from exc
    if not parsed.is_finite() or parsed != parsed.to_integral_value():
        raise ValueError(f"{label}: expected an exact integer")
    result = int(parsed)
    if result > 9_223_372_036_854_775_807:
        raise ValueError(f"{label}: exceeds SQLite's signed 64-bit integer range")
    return result


def _positive_int(value: Any, label: str) -> int:
    parsed = _integer(value, label)
    if parsed <= 0:
        raise ValueError(f"{label}: must be greater than zero")
    return parsed


def _nonnegative_int(value: Any, label: str) -> int:
    parsed = _integer(value, label)
    if parsed < 0:
        raise ValueError(f"{label}: cannot be negative")
    return parsed


def _amount(value: Any, label: str) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label}: expected a number")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{label}: expected a number") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{label}: must be a finite non-negative number")
    try:
        converted = float(parsed)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"{label}: exceeds the supported numeric range") from exc
    if not math.isfinite(converted):
        raise ValueError(f"{label}: exceeds the supported finite numeric range")
    rounded = round(converted, 2)
    if not math.isfinite(rounded):
        raise ValueError(f"{label}: exceeds the supported finite numeric range")
    return rounded


def _valid_date(value: Any, label: str, date_only: bool = False) -> str:
    text = str(value)
    try:
        if date_only:
            datetime.strptime(text, "%Y-%m-%d")
        else:
            if "T" not in text and " " not in text:
                raise ValueError("timestamp has no time component")
            datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        kind = "YYYY-MM-DD" if date_only else "ISO-8601 datetime"
        raise ValueError(f"{label}: expected {kind}, got {text!r}") from exc
    return text


def _normalize_sku_values(data: Any) -> Any:
    """Trim SKU whitespace consistently without mutating the caller's dataset."""
    if not isinstance(data, dict):
        return data
    normalized = dict(data)
    for table in TABLES:
        rows = data.get(table)
        if not isinstance(rows, list):
            continue
        normalized_rows = []
        for row in rows:
            if not isinstance(row, dict):
                normalized_rows.append(row)
                continue
            normalized_row = dict(row)
            sku = normalized_row.get("sku")
            if isinstance(sku, str):
                normalized_row["sku"] = sku.strip()
            normalized_rows.append(normalized_row)
        normalized[table] = normalized_rows
    return normalized


def validate_dataset(data: dict[str, list[dict[str, Any]]]) -> None:
    data = _normalize_sku_values(data)
    if not isinstance(data, dict):
        raise ValueError("Dataset must be a JSON object containing table lists")
    for table in TABLES:
        if table not in data or not isinstance(data[table], list):
            raise ValueError(f"Dataset must contain a list named {table!r}")
    if not data["products"]:
        raise ValueError("Dataset must contain at least one product")

    skus: set[str] = set()
    for row in data["products"]:
        _require(row, ("sku", "name", "category"), "products row")
        sku = str(row["sku"])
        if sku in skus:
            raise ValueError(f"Duplicate product SKU: {row['sku']}")
        skus.add(sku)

    unique_fields = {
        "sales": ("record_id",),
        "orders": ("order_id",),
        "inventory_movements": ("movement_id",),
    }
    for table, fields in unique_fields.items():
        seen: set[str] = set()
        for row in data[table]:
            _require(row, fields, f"{table} row")
            value = str(row[fields[0]])
            if value in seen:
                raise ValueError(f"Duplicate {fields[0]}: {value}")
            seen.add(value)

    snapshot_keys: set[tuple[str, str, str]] = set()
    for row in data["stock_snapshots"]:
        _require(row, ("sku", "warehouse", "snapshot_date", "on_hand"), "stock_snapshots row")
        key = (str(row["sku"]), str(row["warehouse"]), str(row["snapshot_date"]))
        if key in snapshot_keys:
            raise ValueError(f"Duplicate stock snapshot key: {key}")
        snapshot_keys.add(key)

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
    data = _normalize_sku_values(data)
    validate_dataset(data)
    if manifest is not None and not isinstance(manifest, dict):
        raise ValueError("manifest must be a JSON object")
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
        connection.execute(
            "DELETE FROM product_identifiers WHERE sku NOT IN (SELECT sku FROM products)"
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
            if any(not field or not field.strip() for field in reader.fieldnames):
                raise ValueError(f"CSV file contains an empty column name: {path}")
            if len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError(f"CSV file contains duplicate column names: {path}")
            rows = []
            for line_number, row in enumerate(reader, start=2):
                if None in row or any(value is None for value in row.values()):
                    raise ValueError(
                        f"CSV row {line_number} has a different number of fields: {path}"
                    )
                rows.append(row)
            data[table] = rows
    manifest_path = root / "manifest.json"
    if manifest_path.exists():
        if manifest_path.stat().st_size > 64 * 1024:
            raise ValueError("manifest.json exceeds the 64 KiB size limit")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("manifest.json must be valid UTF-8 JSON") from exc
        if not isinstance(manifest, dict):
            raise ValueError("manifest.json must contain a JSON object")
    else:
        manifest = {
            "source_kind": "csv",
            "source_label": f"CSV import: {root.name}",
            "inventory_movements_complete": False,
        }
    return data, manifest
