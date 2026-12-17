from __future__ import annotations

import pytest

from wbops.demo import build_demo_dataset
from wbops.ingest import load_dataset


@pytest.fixture
def loaded_db(tmp_path):
    path = tmp_path / "test.db"
    data, manifest = build_demo_dataset()
    load_dataset(data, manifest, path)
    return path
