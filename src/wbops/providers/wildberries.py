"""Small, read-only client for official Wildberries seller API methods.

The client fetches one page per call. Callers must respect the rate limits of their
specific token category and persist raw source identifiers before normalizing data.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx

STATISTICS_API = "https://statistics-api.wildberries.ru"
ANALYTICS_API = "https://seller-analytics-api.wildberries.ru"
MAX_MAIN_REPORT_ROWS = 80_000
MAX_STOCK_ROWS = 250_000
MAX_NM_IDS = 1_000


class WildberriesAPIError(RuntimeError):
    """Sanitized API error that never includes request headers or the seller token."""

    def __init__(self, status_code: int | None, endpoint: str, reason: str) -> None:
        self.status_code = status_code
        self.endpoint = endpoint
        super().__init__(f"Wildberries API request failed for {endpoint}: {reason}")


@dataclass(frozen=True)
class CursorPage:
    """One Statistics Main Reports page."""

    items: list[dict[str, Any]]
    next_date_from: str | None


@dataclass(frozen=True)
class OffsetPage:
    """One Stocks Report page."""

    items: list[dict[str, Any]]
    next_offset: int | None


class WildberriesClient:
    """Read-only API client; token is read from WB_API_TOKEN by default."""

    def __init__(
        self,
        token: str | None = None,
        *,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if token is not None and not isinstance(token, str):
            raise ValueError("Wildberries token must be a string")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
            raise ValueError("Wildberries timeout must be a positive finite number")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Wildberries timeout must be a positive finite number")
        resolved_token = (token or os.getenv("WB_API_TOKEN", "")).strip()
        if not resolved_token:
            raise ValueError(
                "WB_API_TOKEN is not set. Add your token to the local environment; "
                "do not paste it into source code or commit it."
            )
        self._client = httpx.Client(
            headers={"Authorization": resolved_token, "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
        )

    def __enter__(self) -> WildberriesClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _request_json(
        self,
        method: str,
        base_url: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        try:
            response = self._client.request(
                method,
                f"{base_url}{endpoint}",
                params=params,
                json=json_body,
            )
        except httpx.TimeoutException as exc:
            raise WildberriesAPIError(None, endpoint, "request timed out") from exc
        except httpx.RequestError as exc:
            raise WildberriesAPIError(
                None, endpoint, f"transport error ({type(exc).__name__})"
            ) from exc

        if response.status_code == 204:
            return None
        if response.is_error:
            reasons = {
                400: "invalid request parameters",
                401: "token is missing, invalid or expired",
                402: "the requested service or tariff is unavailable",
                403: "the token does not have permission for this method",
                404: "the requested resource was not found",
                429: "rate limit exceeded; wait for the documented interval",
            }
            reason = reasons.get(response.status_code, f"HTTP {response.status_code}")
            raise WildberriesAPIError(response.status_code, endpoint, reason)

        try:
            payload = response.json()
        except ValueError as exc:
            raise WildberriesAPIError(
                response.status_code, endpoint, "response is not valid JSON"
            ) from exc
        if payload is None:
            raise WildberriesAPIError(
                response.status_code, endpoint, "response JSON must not be null"
            )
        return payload

    @staticmethod
    def _validate_date_from(date_from: str) -> str:
        if not isinstance(date_from, str):
            raise ValueError("date_from must be an ISO-8601 date or datetime string")
        value = date_from.strip()
        if not value:
            raise ValueError("date_from must not be empty")
        try:
            if len(value) == 10:
                date.fromisoformat(value)
            else:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("date_from must be an ISO-8601 date or datetime string") from exc
        return value

    @staticmethod
    def _validate_id_filter(values: list[int] | None, label: str) -> list[int]:
        if values is None:
            return []
        if not isinstance(values, list):
            raise ValueError(f"{label} must be a list of positive integers")
        if len(values) > MAX_NM_IDS:
            raise ValueError(f"{label} cannot contain more than {MAX_NM_IDS} values")
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in values):
            raise ValueError(f"{label} must contain only positive integers")
        if len(values) != len(set(values)):
            raise ValueError(f"{label} must not contain duplicate values")
        return values

    @staticmethod
    def _main_report_page(payload: Any, endpoint: str) -> list[dict[str, Any]]:
        if payload is None:
            return []
        if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
            raise WildberriesAPIError(200, endpoint, "expected a JSON array of records")
        return payload

    def fetch_orders_page(self, date_from: str, *, flag: int = 0) -> CursorPage:
        """Fetch one orders page from Statistics Main Reports.

        With flag=0, next_date_from is returned only when the 80,000-row cap is hit.
        Use the full lastChangeDate value as date_from for the next request.
        """
        if isinstance(flag, bool) or not isinstance(flag, int) or flag not in (0, 1):
            raise ValueError("flag must be integer 0 or 1")
        endpoint = "/api/v1/supplier/orders"
        payload = self._request_json(
            "GET",
            STATISTICS_API,
            endpoint,
            params={"dateFrom": self._validate_date_from(date_from), "flag": flag},
        )
        items = self._main_report_page(payload, endpoint)
        cursor = None
        if flag == 0 and len(items) >= MAX_MAIN_REPORT_ROWS:
            cursor = str(items[-1].get("lastChangeDate") or "") or None
            if cursor is None:
                raise WildberriesAPIError(
                    200, endpoint, "page reached row limit but lastChangeDate is missing"
                )
        return CursorPage(items=items, next_date_from=cursor)

    def fetch_sales_page(self, date_from: str, *, flag: int = 0) -> CursorPage:
        """Fetch one sales/returns page from Statistics Main Reports."""
        if flag not in (0, 1):
            raise ValueError("flag must be 0 or 1")
        endpoint = "/api/v1/supplier/sales"
        payload = self._request_json(
            "GET",
            STATISTICS_API,
            endpoint,
            params={"dateFrom": self._validate_date_from(date_from), "flag": flag},
        )
        items = self._main_report_page(payload, endpoint)
        cursor = None
        if flag == 0 and len(items) >= MAX_MAIN_REPORT_ROWS:
            cursor = str(items[-1].get("lastChangeDate") or "") or None
            if cursor is None:
                raise WildberriesAPIError(
                    200, endpoint, "page reached row limit but lastChangeDate is missing"
                )
        return CursorPage(items=items, next_date_from=cursor)

    def _fetch_stock_page(
        self,
        endpoint: str,
        *,
        nm_ids: list[int] | None = None,
        chrt_ids: list[int] | None = None,
        limit: int = MAX_STOCK_ROWS,
        offset: int = 0,
    ) -> OffsetPage:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_STOCK_ROWS:
            raise ValueError(f"limit must be an integer between 1 and {MAX_STOCK_ROWS}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        validated_nm_ids = self._validate_id_filter(nm_ids, "nm_ids")
        validated_chrt_ids = self._validate_id_filter(chrt_ids, "chrt_ids")

        payload = self._request_json(
            "POST",
            ANALYTICS_API,
            endpoint,
            json_body={
                "nmIds": validated_nm_ids,
                "chrtIds": validated_chrt_ids,
                "limit": limit,
                "offset": offset,
            },
        )
        if payload is None:
            items: list[dict[str, Any]] = []
        else:
            if not isinstance(payload, dict):
                raise WildberriesAPIError(200, endpoint, "expected a JSON object")
            data = payload.get("data")
            if not isinstance(data, dict):
                raise WildberriesAPIError(200, endpoint, "response data must be an object")
            raw_items = data.get("items", [])
            if raw_items is None:
                raw_items = []
            if not isinstance(raw_items, list) or any(
                not isinstance(row, dict) for row in raw_items
            ):
                raise WildberriesAPIError(200, endpoint, "data.items must be an array of objects")
            items = raw_items

        next_offset = offset + len(items) if len(items) == limit else None
        return OffsetPage(items=items, next_offset=next_offset)

    def fetch_wb_stocks_page(
        self,
        *,
        nm_ids: list[int] | None = None,
        chrt_ids: list[int] | None = None,
        limit: int = MAX_STOCK_ROWS,
        offset: int = 0,
    ) -> OffsetPage:
        """Fetch current inventory at WB warehouses (Analytics token category)."""
        return self._fetch_stock_page(
            "/api/analytics/v1/stocks-report/wb-warehouses",
            nm_ids=nm_ids,
            chrt_ids=chrt_ids,
            limit=limit,
            offset=offset,
        )

    def fetch_seller_stocks_page(
        self,
        *,
        nm_ids: list[int] | None = None,
        chrt_ids: list[int] | None = None,
        limit: int = MAX_STOCK_ROWS,
        offset: int = 0,
    ) -> OffsetPage:
        """Fetch current inventory at seller warehouses (Personal / Service tokens)."""
        return self._fetch_stock_page(
            "/api/analytics/v1/stocks-report/seller-warehouses",
            nm_ids=nm_ids,
            chrt_ids=chrt_ids,
            limit=limit,
            offset=offset,
        )
