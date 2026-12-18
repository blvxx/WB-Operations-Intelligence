from __future__ import annotations

import json
import sqlite3
import sys

import pytest

from wbops.backup import backup_database, restore_database
from wbops.cli import main
from wbops.db import connect, get_summary
from wbops.identity import (
    register_product_identifier,
    register_warehouse_identifier,
    resolve_product_identifier,
    resolve_warehouse_identifier,
)
from wbops.demo import load_demo
from wbops.staging import get_staging_summary, stage_wb_export


def _seed_database(path):
    load_demo(str(path))
    export = path.parent / "staged-sales.json"
    payload = {
        "source": "wildberries_statistics_sales",
        "fetched_at": "2026-12-17T10:00:00+00:00",
        "request": {"dateFrom": "2026-12-01T00:00:00", "flag": 0},
        "row_count": 1,
        "items": [{"srid": "synthetic-order-1", "nmId": 1001}],
        "note": "Synthetic backup regression fixture",
    }
    export.write_text(json.dumps(payload), encoding="utf-8")
    stage_wb_export(export, path)
    return payload


def test_backup_and_restore_preserve_canonical_data_and_raw_staging(tmp_path):
    source = tmp_path / "live.db"
    backup = tmp_path / "backups" / "wbops.db"
    restored = tmp_path / "restored" / "wbops.db"
    payload = _seed_database(source)

    with connect(source) as connection:
        sku = connection.execute(
            "SELECT sku FROM products ORDER BY sku LIMIT 1"
        ).fetchone()[0]
        warehouse = connection.execute(
            "SELECT warehouse FROM stock_snapshots ORDER BY warehouse LIMIT 1"
        ).fetchone()[0]
    register_product_identifier(
        "nm_id", "1001", sku,
        account_scope="seller-main", source="synthetic_backup_fixture",
        observed_at="2026-12-18T10:00:00Z", db_path=source,
    )
    register_warehouse_identifier(
        "wb", "77", warehouse,
        account_scope="seller-main", source="synthetic_backup_fixture",
        display_name="Synthetic WB warehouse",
        observed_at="2026-12-18T10:00:00Z", db_path=source,
    )

    backup_result = backup_database(source, backup)
    restore_result = restore_database(backup, restored)

    assert backup_result["integrity_check"] == "ok"
    assert restore_result["integrity_check"] == "ok"
    assert backup_result["table_count"] == restore_result["table_count"]
    assert restore_result["restored_from"] == str(backup)
    assert backup.exists() and restored.exists()
    assert list(backup.parent.glob(".wbops.db.*.sqlite.tmp")) == []
    assert list(restored.parent.glob(".wbops.db.*.sqlite.tmp")) == []

    source_summary = get_summary(source)
    restored_summary = get_summary(restored)
    assert restored_summary["sku_count"] == source_summary["sku_count"]
    assert get_staging_summary(restored)["page_count"] == 1
    assert resolve_product_identifier(
        "nm_id", "1001", account_scope="seller-main", db_path=restored
    ) == sku
    assert resolve_warehouse_identifier(
        "wb", "77", account_scope="seller-main", db_path=restored
    ) == warehouse

    with connect(restored) as connection:
        stored = connection.execute(
            "SELECT payload_json FROM api_staging_pages"
        ).fetchone()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    assert integrity == "ok"
    assert json.loads(stored["payload_json"]) == payload


def test_backup_refuses_to_overwrite_an_existing_file(tmp_path):
    source = tmp_path / "live.db"
    _seed_database(source)
    backup = tmp_path / "existing-backup.db"
    backup.write_bytes(b"keep this file")

    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        backup_database(source, backup)

    assert backup.read_bytes() == b"keep this file"


def test_restore_refuses_to_overwrite_an_existing_database(tmp_path):
    source = tmp_path / "live.db"
    _seed_database(source)
    backup = tmp_path / "backup.db"
    backup_database(source, backup)
    destination = tmp_path / "existing.db"
    destination.write_bytes(b"existing database stays untouched")

    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        restore_database(backup, destination)

    assert destination.read_bytes() == b"existing database stays untouched"


def test_restore_rejects_corrupt_or_unrelated_sqlite_files_without_creating_target(tmp_path):
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"not a sqlite database")
    target = tmp_path / "restored.db"

    with pytest.raises(ValueError, match="valid SQLite database"):
        restore_database(corrupt, target)
    assert not target.exists()
    assert list(tmp_path.glob(".restored.db.*.sqlite.tmp")) == []

    unrelated = tmp_path / "unrelated.db"
    with sqlite3.connect(unrelated) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
    with pytest.raises(ValueError, match="missing required WB Operations tables"):
        restore_database(unrelated, target)
    assert not target.exists()


def test_backup_rejects_missing_or_symlink_sources(tmp_path):
    with pytest.raises(FileNotFoundError):
        backup_database(tmp_path / "missing.db", tmp_path / "backup.db")

    source = tmp_path / "source.db"
    _seed_database(source)
    link = tmp_path / "source-link.db"
    try:
        link.symlink_to(source)
    except OSError:
        pytest.skip("Symlinks are unavailable on this filesystem")
    with pytest.raises(ValueError, match="must not be a symbolic link"):
        backup_database(link, tmp_path / "linked-backup.db")


def test_backup_and_restore_cli_use_new_database_paths(tmp_path, monkeypatch, capsys):
    source = tmp_path / "live.db"
    _seed_database(source)
    backup = tmp_path / "backup.db"
    restored = tmp_path / "restored.db"

    monkeypatch.setattr(
        sys, "argv",
        ["wbops", "--db", str(source), "backup", "--output", str(backup)],
    )
    main()
    backup_output = json.loads(capsys.readouterr().out)
    assert backup_output["integrity_check"] == "ok"

    monkeypatch.setattr(
        sys, "argv",
        ["wbops", "--db", str(restored), "restore", "--input", str(backup)],
    )
    main()
    restore_output = json.loads(capsys.readouterr().out)
    assert restore_output["integrity_check"] == "ok"
    assert get_staging_summary(restored)["page_count"] == 1
