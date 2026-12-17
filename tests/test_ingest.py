from __future__ import annotations

from pathlib import Path

import pytest

from wbops.demo import build_demo_dataset
from wbops.ingest import load_dataset, read_csv_bundle


def test_sample_csv_bundle_is_importable(tmp_path):
    sample = Path(__file__).parents[1] / "examples" / "sample_csv"
    data, manifest = read_csv_bundle(sample)
    result = load_dataset(data, manifest, tmp_path / "sample.db")
    assert result["loaded"]["products"] == 1
    assert manifest["inventory_movements_complete"] is True


def test_incomplete_movement_manifest_disables_reconciliation(tmp_path):
    from wbops.analytics import get_reconciliation

    data, manifest = build_demo_dataset()
    manifest["inventory_movements_complete"] = False
    db_path = tmp_path / "unverified.db"
    load_dataset(data, manifest, db_path)
    result = get_reconciliation(db_path)
    assert result["status"] == "not_verifiable"
    assert result["rows"] == []


def test_invalid_dataset_does_not_replace_existing_data(tmp_path):
    from wbops.db import get_summary

    db_path = tmp_path / "safe.db"
    data, manifest = build_demo_dataset()
    load_dataset(data, manifest, db_path)
    before = get_summary(db_path)["orders_count"]

    broken, broken_manifest = build_demo_dataset()
    broken["sales"][0]["quantity"] = 0
    with pytest.raises(ValueError, match="greater than zero"):
        load_dataset(broken, broken_manifest, db_path)

    assert get_summary(db_path)["orders_count"] == before
