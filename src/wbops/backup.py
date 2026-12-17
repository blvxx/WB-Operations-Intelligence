"""Safe SQLite backup and restore helpers for the local WB Operations MVP."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

REQUIRED_TABLES = {
    "products",
    "sales",
    "orders",
    "stock_snapshots",
    "inventory_movements",
    "dataset_meta",
}


def _validate_database(connection: sqlite3.Connection, label: str) -> dict[str, Any]:
    try:
        integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
        table_rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"{label} is not a valid SQLite database") from exc

    integrity = [str(row[0]) for row in integrity_rows]
    if integrity != ["ok"]:
        detail = "; ".join(integrity[:5]) or "no integrity result"
        raise ValueError(f"{label} failed SQLite integrity_check: {detail}")

    tables = {str(row[0]) for row in table_rows}
    missing = sorted(REQUIRED_TABLES - tables)
    if missing:
        raise ValueError(f"{label} is missing required WB Operations tables: {', '.join(missing)}")

    return {"integrity_check": "ok", "table_count": len(tables), "tables": tables}


def _readonly_uri(path: Path) -> str:
    return path.resolve().as_uri() + "?mode=ro"


def _copy_verified_database(source: str | Path, destination: str | Path, *, label: str) -> dict[str, Any]:
    source_path = Path(source)
    destination_path = Path(destination)

    if source_path.is_symlink():
        raise ValueError(f"{label} source must not be a symbolic link")
    if not source_path.is_file():
        raise FileNotFoundError(f"{label} source file does not exist: {source_path}")
    if destination_path.is_symlink() or destination_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing database file: {destination_path}")
    if source_path.resolve() == destination_path.resolve():
        raise ValueError("Source and destination database paths must be different")

    destination_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{destination_path.name}.",
            suffix=".sqlite.tmp",
            dir=destination_path.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)

        with closing(sqlite3.connect(_readonly_uri(source_path), uri=True, timeout=30.0)) as source_connection:
            source_info = _validate_database(source_connection, "Source database")
            with closing(sqlite3.connect(temporary_path, timeout=30.0)) as destination_connection:
                source_connection.backup(destination_connection, pages=256)
                destination_connection.commit()
                destination_info = _validate_database(destination_connection, "Copied database")

        # Publish only a fully verified file. os.link fails atomically if another
        # process creates the destination between the initial check and publication.
        os.link(temporary_path, destination_path)
        size_bytes = destination_path.stat().st_size
        return {
            "path": str(destination_path),
            "size_bytes": size_bytes,
            "integrity_check": destination_info["integrity_check"],
            "table_count": destination_info["table_count"],
            "source_table_count": source_info["table_count"],
        }
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"{label} could not read or copy the SQLite database") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def backup_database(database_path: str | Path, backup_path: str | Path) -> dict[str, Any]:
    """Create an online, integrity-checked backup without replacing an existing file."""
    return _copy_verified_database(database_path, backup_path, label="Backup")


def restore_database(backup_path: str | Path, database_path: str | Path) -> dict[str, Any]:
    """Restore a verified backup into a new path; an existing database is never overwritten."""
    result = _copy_verified_database(backup_path, database_path, label="Restore")
    result["restored_from"] = str(backup_path)
    return result
