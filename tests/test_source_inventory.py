from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from wbops.collection import collect_wildberries_pages
from wbops.providers.wildberries import OffsetPage
from wbops.source_inventory import (
    get_source_stock_summary,
    list_source_stock_scopes,
)

SOURCE = "wildberries_analytics_wb_warehouses"
SCOPE = "seller-main"


class FakeClock:
    def __init__(self):
        self.current = datetime(2026, 12, 19, 8, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


class FakeStockClient:
    def __init__(self, pages: dict[int, OffsetPage]):
        self.pages = pages

    def fetch_wb_stocks_page(self, *, nm_ids=None, limit=250000, offset=0):
        return self.pages[offset]


def stock_row(
    nm_id: int,
    chrt_id: int,
    warehouse_id: int,
    quantity: int,
    **overrides,
) -> dict:
    item = {
        "nmId": nm_id,
        "chrtId": chrt_id,
        "warehouseId": warehouse_id,
        "warehouseName": "Склад WB",
        "regionName": "Московская область",
        "quantity": quantity,
        "inWayToClient": 2,
        "inWayFromClient": 1,
    }
    item.update(overrides)
    return item


def collect(
    database,
    pages: dict[int, OffsetPage],
    *,
    max_pages: int = 10,
    nm_ids: list[int] | None = None,
):
    clock = FakeClock()
    return collect_wildberries_pages(
        FakeStockClient(pages),
        source=SOURCE,
        account_scope=SCOPE,
        token_type="personal",
        db_path=database,
        max_pages=max_pages,
        nm_ids=nm_ids,
        limit=10,
        sleep_fn=clock.sleep,
        now_fn=clock.now,
    )


def test_completed_stock_collection_exposes_only_verified_aggregates(tmp_path):
    database = tmp_path / "wbops.db"
    collect(
        database,
        {
            0: OffsetPage(
                items=[
                    stock_row(1001, 2001, 77, 12),
                    stock_row(1002, 2002, 77, 8),
                ],
                next_offset=2,
            ),
            2: OffsetPage(
                items=[stock_row(1003, 2003, 88, 30)],
                next_offset=None,
            ),
        },
    )

    result = get_source_stock_summary(database, account_scope=SCOPE)
    item = next(source for source in result["sources"] if source["source"] == SOURCE)

    assert list_source_stock_scopes(database) == [SCOPE]
    assert item["status"] == "complete"
    assert item["page_count"] == 2
    assert item["landing_page_count"] == 2
    assert item["row_count"] == 3
    assert item["validated_count"] == 3
    assert item["quarantined_count"] == 0
    assert item["distinct_product_count"] == 3
    assert item["distinct_variant_count"] == 3
    assert item["distinct_warehouse_count"] == 2
    assert item["quantity_total"] == 50
    assert item["in_way_to_client_total"] == 6
    assert item["in_way_from_client_total"] == 3

    serialized = json.dumps(result, ensure_ascii=False)
    assert "1001" not in serialized
    assert "2001" not in serialized
    assert "Склад WB" not in serialized


def test_quarantined_stock_rows_withhold_the_full_quantity_total(tmp_path):
    database = tmp_path / "wbops.db"
    collect(
        database,
        {
            0: OffsetPage(
                items=[
                    stock_row(1001, 2001, 77, 7),
                    stock_row(1002, 2002, 77, 50, nmId=True),
                ],
                next_offset=None,
            )
        },
    )

    result = get_source_stock_summary(database, account_scope=SCOPE)
    item = next(source for source in result["sources"] if source["source"] == SOURCE)

    assert item["status"] == "quarantined_rows"
    assert item["validated_count"] == 1
    assert item["quarantined_count"] == 1
    assert item["validated_quantity_subtotal"] == 7
    assert item["quantity_total"] is None
    assert item["in_way_to_client_total"] is None


def test_duplicate_item_warehouse_keys_withhold_the_full_quantity_total(tmp_path):
    database = tmp_path / "wbops.db"
    collect(
        database,
        {
            0: OffsetPage(
                items=[
                    stock_row(1001, 2001, 77, 7),
                    stock_row(1001, 2001, 77, 9),
                ],
                next_offset=None,
            )
        },
    )

    result = get_source_stock_summary(database, account_scope=SCOPE)
    item = next(source for source in result["sources"] if source["source"] == SOURCE)

    assert item["status"] == "duplicate_rows"
    assert item["duplicate_row_count"] == 1
    assert item["validated_quantity_subtotal"] == 16
    assert item["quantity_total"] is None


def test_partial_collection_does_not_publish_a_quantity_total(tmp_path):
    database = tmp_path / "wbops.db"
    result = collect(
        database,
        {
            0: OffsetPage(
                items=[stock_row(1001, 2001, 77, 7)],
                next_offset=1,
            )
        },
        max_pages=1,
    )

    summary = get_source_stock_summary(database, account_scope=SCOPE)
    item = next(source for source in summary["sources"] if source["source"] == SOURCE)

    assert result["status"] == "limit_reached"
    assert item["status"] == "no_complete_collection"
    assert item["latest_attempt_status"] == "limit_reached"
    assert item["quantity_total"] is None


def test_invalid_account_scope_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="account_scope"):
        get_source_stock_summary(tmp_path / "wbops.db", account_scope="seller main")
