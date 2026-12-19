from __future__ import annotations

import json

from wbops.source_status import get_source_status
from wbops.staging import stage_wb_export


def test_source_status_exposes_order_feed_landing_counts_without_identifiers(
    loaded_db, tmp_path
):
    from wbops.db import get_summary
    from wbops.staging import get_staging_summary

    before_summary = get_summary(loaded_db)
    export = tmp_path / "order-feed.json"
    valid_item = {
        "srid": "private-order-feed-001",
        "nmId": 123,
        "chrtId": 456,
        "createdAt": "2026-12-17T10:00:00+03:00",
        "updatedAt": "2026-12-18T09:00:00+03:00",
        "status": "buyout",
        "sellerPrice": 1500,
        "warehouseName": "Warehouse",
        "isMp": False,
        "isB2b": False,
    }
    quarantined_item = {
        **valid_item,
        "srid": "private-order-feed-002",
        "status": "futureProviderStatus",
    }
    payload = {
        "source": "wildberries_analytics_order_feed",
        "fetched_at": "2026-12-18T08:00:00+00:00",
        "request": {
            "selectedPeriod": {
                "start": "2026-12-17T00:00:00+03:00",
                "end": "2026-12-18T00:00:00+03:00",
            },
            "pagination": {"offset": 0, "limit": 50},
        },
        "row_count": 2,
        "snapshot_time": "2026-12-18T07:00:00Z",
        "currency": "RUB",
        "items": [valid_item, quarantined_item],
    }
    export.write_text(json.dumps(payload), encoding="utf-8")
    stage_wb_export(export, loaded_db, account_scope="seller-main")

    result = get_source_status(loaded_db)
    landing = result["raw_api_staging"]["order_feed_landing"]
    source = next(
        item for item in result["raw_api_staging"]["sources"]
        if item["source"] == "wildberries_analytics_order_feed"
    )

    assert landing == {
        "status": "typed_source_landing",
        "snapshot_count": 1,
        "record_count": 2,
        "validated_count": 1,
        "quarantined_count": 1,
        "last_fetched_at": "2026-12-18T08:00:00+00:00",
    }
    assert source["status"] == "typed_source_landing"
    assert source["landing_record_count"] == 2
    assert source["landing_validated_count"] == 1
    assert source["landing_quarantined_count"] == 1
    assert result["normalization"]["implementation_state"] == "not_implemented"
    assert result["normalization"]["source_landing_state"] == "partial"
    assert get_summary(loaded_db) == before_summary
    assert "private-order-feed-001" not in json.dumps(result)
    assert "private-order-feed-002" not in json.dumps(result)

    staging_summary = get_staging_summary(loaded_db)
    assert staging_summary["order_feed_landing"] == landing
