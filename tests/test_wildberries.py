from __future__ import annotations

import httpx
import pytest

from wbops.providers.wildberries import (
    WildberriesAPIError,
    WildberriesClient,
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
