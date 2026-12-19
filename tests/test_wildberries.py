from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from wbops.providers.wildberries import (
    WildberriesAPIError,
    WildberriesClient,
    _parse_retry_after,
)


def test_client_requires_token(monkeypatch):
    monkeypatch.delenv("WB_API_TOKEN", raising=False)
    with pytest.raises(ValueError, match="WB_API_TOKEN"):
        WildberriesClient()


def test_orders_page_uses_statistics_endpoint_and_safe_cursor(monkeypatch):
    import wbops.providers.wildberries as wb

    monkeypatch.setattr(wb, "MAX_MAIN_REPORT_ROWS", 2)
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[
                {"srid": "order-1", "lastChangeDate": "2026-12-17T10:00:00"},
                {"srid": "order-2", "lastChangeDate": "2026-12-17T10:01:00"},
            ],
        )

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        page = client.fetch_orders_page("2026-12-17T00:00:00")

    assert page.next_date_from == "2026-12-17T10:01:00"
    assert requests[0].url.host == "statistics-api.wildberries.ru"
    assert requests[0].url.path == "/api/v1/supplier/orders"
    assert requests[0].url.params["dateFrom"] == "2026-12-17T00:00:00"
    assert requests[0].headers["Authorization"] == "test-token"


def test_sales_page_returns_empty_list_for_no_content():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        page = client.fetch_sales_page("2026-12-17")

    assert page.items == []
    assert page.next_date_from is None


def test_stock_page_uses_analytics_api_and_offset_pagination():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "data": {
                    "items": [
                        {
                            "nmId": 123,
                            "chrtId": 456,
                            "warehouseName": "Склад WB РФ",
                            "quantity": 43,
                            "inWayToClient": 14,
                            "inWayFromClient": 11,
                        }
                    ]
                }
            },
        )

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        page = client.fetch_wb_stocks_page(nm_ids=[123], limit=1, offset=10)

    assert page.next_offset == 11
    assert requests[0].url.host == "seller-analytics-api.wildberries.ru"
    assert requests[0].url.path == "/api/analytics/v1/stocks-report/wb-warehouses"
    assert requests[0].headers["Authorization"] == "test-token"
    assert requests[0].read() == b'{"nmIds":[123],"chrtIds":[],"limit":1,"offset":10}'


def test_permission_error_does_not_expose_token():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Access denied")

    token = "secret-token-value"
    with WildberriesClient(token, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WildberriesAPIError) as error:
            client.fetch_orders_page("2026-12-17")

    assert error.value.status_code == 403
    assert token not in str(error.value)



@pytest.mark.parametrize("bad_date", ["", "not-a-date", "2026-13-40", None, 123])
def test_main_report_rejects_invalid_date_from_before_network(bad_date):
    with WildberriesClient("test-token", transport=httpx.MockTransport(
        lambda _: pytest.fail("Network must not be called for invalid date_from")
    )) as client:
        with pytest.raises(ValueError, match="date_from"):
            client.fetch_orders_page(bad_date)


@pytest.mark.parametrize("bad_flag", [True, False, 0.0, "0", 2])
def test_main_report_rejects_non_integer_or_out_of_range_flag(bad_flag):
    with WildberriesClient("test-token", transport=httpx.MockTransport(
        lambda _: pytest.fail("Network must not be called for invalid flag")
    )) as client:
        with pytest.raises(ValueError, match="flag"):
            client.fetch_orders_page("2026-12-17", flag=bad_flag)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"nm_ids": [-1]},
        {"nm_ids": [True]},
        {"nm_ids": [1.5]},
        {"nm_ids": [1, 1]},
        {"chrt_ids": [0]},
        {"chrt_ids": [False]},
        {"chrt_ids": "123"},
        {"limit": 1.5},
        {"offset": 1.5},
        {"offset": True},
    ],
)
def test_stock_filters_reject_invalid_types_and_values_before_network(kwargs):
    with WildberriesClient("test-token", transport=httpx.MockTransport(
        lambda _: pytest.fail("Network must not be called for invalid stock filters")
    )) as client:
        with pytest.raises(ValueError):
            client.fetch_wb_stocks_page(**kwargs)


def test_stock_filters_support_both_valid_identifier_lists():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": {"items": []}})

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        client.fetch_seller_stocks_page(nm_ids=[1, 2], chrt_ids=[10, 20], limit=10)

    assert requests[0].read() == b'{"nmIds":[1,2],"chrtIds":[10,20],"limit":10,"offset":0}'



@pytest.mark.parametrize("payload", [None, {}, {"data": []}, {"data": {"items": "bad"}}])
def test_stock_page_rejects_malformed_success_response(payload):
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WildberriesAPIError):
            client.fetch_wb_stocks_page(limit=10)


def test_http_200_json_null_is_not_mistaken_for_an_empty_page():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"null", headers={"content-type": "application/json"})

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WildberriesAPIError, match="must not be null"):
            client.fetch_orders_page("2026-12-17")



def test_order_feed_page_uses_analytics_endpoint_and_snapshot_pagination():
    requests = []
    order = {
        "srid": "fixture-order",
        "nmId": 123,
        "chrtId": 456,
        "createdAt": "2026-12-17T10:00:00+03:00",
        "updatedAt": "2026-12-18T09:00:00+03:00",
        "status": "buyout",
        "sellerPrice": 1500,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "data": {
                    "snapshotTime": "2026-12-18T07:00:00Z",
                    "currency": "RUB",
                    "orders": [order],
                }
            },
        )

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        page = client.fetch_order_feed_page(
            "2026-12-17T00:00:00+03:00",
            "2026-12-18T00:00:00+03:00",
            offset=50,
            limit=10,
            snapshot_time="2026-12-18T07:00:00Z",
            nm_ids=[123],
            subject_ids=[10],
            brand_names=["Brand"],
            tag_ids=[7],
        )

    assert requests[0].method == "POST"
    assert requests[0].url.host == "seller-analytics-api.wildberries.ru"
    assert requests[0].url.path == "/api/analytics/v1/order-feed"
    assert requests[0].headers["Authorization"] == "test-token"
    request_body = json.loads(requests[0].read())
    assert request_body == {
        "selectedPeriod": {
            "start": "2026-12-17T00:00:00+03:00",
            "end": "2026-12-18T00:00:00+03:00",
        },
        "nmIds": [123],
        "subjectIds": [10],
        "brandNames": ["Brand"],
        "tagIds": [7],
        "pagination": {
            "snapshotTime": "2026-12-18T07:00:00Z",
            "offset": 50,
            "limit": 10,
        },
    }
    assert page.items == [order]
    assert page.snapshot_time == "2026-12-18T07:00:00Z"
    assert page.currency == "RUB"
    assert page.next_offset == 51


def test_order_feed_first_page_omits_snapshot_and_empty_page_stops_pagination():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        assert body["pagination"] == {"offset": 0, "limit": 50}
        return httpx.Response(
            200,
            json={
                "data": {
                    "snapshotTime": "2026-12-18T07:00:00Z",
                    "currency": "RUB",
                    "orders": [],
                }
            },
        )

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        page = client.fetch_order_feed_page(
            "2026-12-17T00:00:00+03:00", "2026-12-18T00:00:00+03:00"
        )

    assert page.items == []
    assert page.next_offset is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start": "2026-12-17T00:00:00", "end": "2026-12-18T00:00:00+03:00"},
        {"start": "2026-12-17T00:00:00+03:00", "end": "2026-12-18T00:00:00"},
        {"start": "2026-12-18T00:00:00+03:00", "end": "2026-12-17T00:00:00+03:00"},
        {"start": "2026-12-17T00:00:00+03:00", "end": "2026-12-18T00:00:00+04:00"},
        {"offset": 1},
        {"offset": -1},
        {"limit": 0},
        {"limit": 10001},
        {"nm_ids": [1] * 1001},
        {"subject_ids": [1] * 51},
        {"tag_ids": [1] * 51},
        {"brand_names": ["Brand"] * 51},
        {"brand_names": [""]},
        {"brand_names": ["Brand", "Brand"]},
    ],
)
def test_order_feed_rejects_invalid_period_pagination_and_filters_before_network(kwargs):
    arguments = {
        "start": "2026-12-17T00:00:00+03:00",
        "end": "2026-12-18T00:00:00+03:00",
    }
    arguments.update(kwargs)
    with WildberriesClient(
        "test-token",
        transport=httpx.MockTransport(lambda _: pytest.fail("Network must not be called")),
    ) as client:
        with pytest.raises(ValueError):
            client.fetch_order_feed_page(**arguments)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"data": []},
        {"data": {"orders": "bad", "currency": "RUB", "snapshotTime": "2026-12-18T07:00:00Z"}},
        {"data": {"orders": [1], "currency": "RUB", "snapshotTime": "2026-12-18T07:00:00Z"}},
        {"data": {"orders": [], "currency": "", "snapshotTime": "2026-12-18T07:00:00Z"}},
        {"data": {"orders": [], "currency": "RUB", "snapshotTime": "not-a-date"}},
    ],
)
def test_order_feed_rejects_malformed_success_response(payload):
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with WildberriesClient("test-token", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WildberriesAPIError):
            client.fetch_order_feed_page(
                "2026-12-17T00:00:00+03:00", "2026-12-18T00:00:00+03:00"
            )



def test_429_error_exposes_retry_after_seconds_without_response_body_or_token():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            text="private provider details",
            headers={"Retry-After": "37"},
        )

    token = "do-not-leak-token"
    with WildberriesClient(token, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WildberriesAPIError) as error:
            client.fetch_orders_page("2026-12-17")

    assert error.value.status_code == 429
    assert error.value.retry_after_seconds == 37
    assert token not in str(error.value)
    assert "private provider details" not in str(error.value)


def test_parse_retry_after_supports_http_date_and_past_deadlines():
    now = datetime(2026, 12, 19, 8, 0, tzinfo=UTC)
    future = format_datetime(now + timedelta(seconds=90), usegmt=True)
    past = format_datetime(now - timedelta(seconds=30), usegmt=True)

    assert _parse_retry_after(future, now=now) == 90
    assert _parse_retry_after(past, now=now) == 0
    assert _parse_retry_after("not-an-http-date", now=now) is None
