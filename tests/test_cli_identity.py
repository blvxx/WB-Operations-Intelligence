from __future__ import annotations

import json
import sys

import pytest

from wbops.cli import main


def _run(monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["wbops", *args])
    main()


def test_product_identity_commands_register_resolve_and_report_counts(
    loaded_db, monkeypatch, capsys
):
    from wbops.db import connect

    with connect(loaded_db) as connection:
        sku = connection.execute(
            "SELECT sku FROM products ORDER BY sku LIMIT 1"
        ).fetchone()[0]

    base = ["--db", str(loaded_db), "identity"]
    _run(
        monkeypatch,
        base + [
            "product-add",
            "--identifier-type", "barcode",
            "--identifier-value", "0000123456789",
            "--sku", sku,
            "--account-scope", "seller-main",
            "--source", "manual",
        ],
    )
    added = json.loads(capsys.readouterr().out)
    assert added["identifier_value"] == "0000123456789"
    assert added["sku"] == sku

    _run(
        monkeypatch,
        base + [
            "product-resolve",
            "--identifier-type", "barcode",
            "--identifier-value", "0000123456789",
            "--account-scope", "seller-main",
        ],
    )
    resolved = json.loads(capsys.readouterr().out)
    assert resolved == {"resolved": True, "sku": sku}

    _run(monkeypatch, base + ["status"])
    status = json.loads(capsys.readouterr().out)
    assert status["status"] == "configured"
    assert status["product_identifier_count"] == 1


def test_warehouse_identity_commands_resolve_and_reject_conflicts(
    loaded_db, monkeypatch, capsys
):
    base = ["--db", str(loaded_db), "identity"]
    _run(
        monkeypatch,
        base + [
            "warehouse-add",
            "--warehouse-type", "wb",
            "--provider-warehouse-id", "77",
            "--canonical-warehouse", "Коледино",
            "--account-scope", "seller-main",
            "--source", "manual",
            "--display-name", "Коледино",
        ],
    )
    added = json.loads(capsys.readouterr().out)
    assert added["canonical_warehouse"] == "Коледино"

    _run(
        monkeypatch,
        base + [
            "warehouse-resolve",
            "--warehouse-type", "wb",
            "--provider-warehouse-id", "77",
            "--account-scope", "seller-main",
        ],
    )
    resolved = json.loads(capsys.readouterr().out)
    assert resolved == {"resolved": True, "canonical_warehouse": "Коледино"}

    with pytest.raises(SystemExit) as error:
        _run(
            monkeypatch,
            base + [
                "warehouse-add",
                "--warehouse-type", "wb",
                "--provider-warehouse-id", "77",
                "--canonical-warehouse", "Другой склад",
                "--account-scope", "seller-main",
                "--source", "manual",
            ],
        )
    assert error.value.code == 2
    assert "already mapped" in capsys.readouterr().err
