"""Small, read-only client for official Wildberries seller API methods.

The client fetches one page per call. Callers must respect the rate limits of their
specific token category and persist raw source identifiers before normalizing data.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

STATISTICS_API = "https://statistics-api.wildberries.ru"
ANALYTICS_API = "https://seller-analytics-api.wildberries.ru"
MAX_MAIN_REPORT_ROWS = 80_000
MAX_STOCK_ROWS = 250_000
MAX_NM_IDS = 1_000
MAX_ORDER_FEED_LIMIT = 10_000
MAX_ORDER_FEED_FILTER_IDS = 50
MAX_ORDER_FEED_BRANDS = 50


class WildberriesAPIError(RuntimeError):
    """Sanitized API error that never includes request headers or the seller token."""

    def __init__(
        self,
        status_code: int | None,
        endpoint: str,
        reason: str,
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        self.status_code = status_code
        self.endpoint = endpoint
        self.retry_after_seconds = retry_after_seconds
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


@dataclass(frozen=True)
class OrderFeedPage:
    """One snapshot-consistent Order Feed page."""

    items: list[dict[str, Any]]
    snapshot_time: str
    currency: str
    next_offset: int | None
    request: dict[str, Any]


def _parse_retry_after(
    value: str | None,
    *,
    now: datetime | None = None,
) -> float | None:
    """Parse Retry-After as delta-seconds or an HTTP date; never return a negative delay."""
    if not isinstance(value, str) or not value.strip():
        return None

    raw = value.strip()
    try:
        seconds = float(raw)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None or retry_at.utcoffset() is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        current = now or datetime.now(UTC)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware") from None
        seconds = (retry_at.astimezone(UTC) - current.astimezone(UTC)).total_seconds()

    if not math.isfinite(seconds):
        return None
    return max(0.0, seconds)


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
            retry_after = (
                _parse_retry_after(response.headers.get("Retry-After"))
                if response.status_code == 429 or 500 <= response.status_code <= 599
                else None
            )
            raise WildberriesAPIError(
                response.status_code,
                endpoint,
                reason,
                retry_after_seconds=retry_after,
            )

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
    def _validate_id_filter(
        values: list[int] | None, label: str, *, maximum: int = MAX_NM_IDS
    ) -> list[int]:
        if values is None:
            return []
        if not isinstance(values, list):
            raise ValueError(f"{label} must be a list of positive integers")
        if len(values) > maximum:
            raise ValueError(f"{label} cannot contain more than {maximum} values")
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in values):
            raise ValueError(f"{label} must contain only positive integers")
        if len(values) != len(set(values)):
            raise ValueError(f"{label} must not contain duplicate values")
        return values

    @staticmethod
    def _validate_text_filter(
        values: list[str] | None, label: str, *, maximum: int
    ) -> list[str]:
        if values is None:
            return []
        if not isinstance(values, list):
            raise ValueError(f"{label} must be a list of non-empty strings")
        if len(values) > maximum:
            raise ValueError(f"{label} cannot contain more than {maximum} values")
        normalized: list[str] = []
        for value in values:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{label} must contain only non-empty strings")
            normalized.append(value.strip())
        if len(normalized) != len(set(normalized)):
            raise ValueError(f"{label} must not contain duplicate values")
        return normalized

    @staticmethod
    def _validate_offset_datetime(value: str, label: str) -> tuple[str, datetime]:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be an ISO-8601 datetime with timezone offset")
        normalized = value.strip()
        try:
            parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(
                f"{label} must be an ISO-8601 datetime with timezone offset"
            ) from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(f"{label} must include a timezone offset")
        return normalized, parsed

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

    def fetch_order_feed_page(
        self,
        start: str,
        end: str,
        *,
        offset: int = 0,
        limit: int = 50,
        snapshot_time: str | None = None,
        nm_ids: list[int] | None = None,
        subject_ids: list[int] | None = None,
        brand_names: list[str] | None = None,
        tag_ids: list[int] | None = None,
    ) -> OrderFeedPage:
        """Fetch one Order Feed page; callers must reuse snapshot_time across a page walk.

        Wildberries selects rows by current-status time and exposes a 31-day window.
        The method fetches one page only. The resumable collector owns bounded retries
        and token-specific pacing; direct one-page calls surface retryable errors.
        """
        start_value, start_dt = self._validate_offset_datetime(start, "start")
        end_value, end_dt = self._validate_offset_datetime(end, "end")
        if start_dt.utcoffset() != end_dt.utcoffset():
            raise ValueError("start and end must use the same timezone offset")
        if start_dt > end_dt:
            raise ValueError("start must be earlier than or equal to end")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_ORDER_FEED_LIMIT
        ):
            raise ValueError(
                f"limit must be an integer between 1 and {MAX_ORDER_FEED_LIMIT}"
            )
        if offset > 0 and snapshot_time is None:
            raise ValueError("snapshot_time is required when offset is greater than zero")

        pagination: dict[str, Any] = {"offset": offset, "limit": limit}
        if snapshot_time is not None:
            normalized_snapshot, _ = self._validate_offset_datetime(
                snapshot_time, "snapshot_time"
            )
            pagination["snapshotTime"] = normalized_snapshot

        request_body: dict[str, Any] = {
            "selectedPeriod": {"start": start_value, "end": end_value},
            "nmIds": self._validate_id_filter(nm_ids, "nm_ids"),
            "subjectIds": self._validate_id_filter(
                subject_ids, "subject_ids", maximum=MAX_ORDER_FEED_FILTER_IDS
            ),
            "brandNames": self._validate_text_filter(
                brand_names, "brand_names", maximum=MAX_ORDER_FEED_BRANDS
            ),
            "tagIds": self._validate_id_filter(
                tag_ids, "tag_ids", maximum=MAX_ORDER_FEED_FILTER_IDS
            ),
            "pagination": pagination,
        }

        endpoint = "/api/analytics/v1/order-feed"
        payload = self._request_json(
            "POST", ANALYTICS_API, endpoint, json_body=request_body
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            raise WildberriesAPIError(200, endpoint, "response data must be an object")

        data = payload["data"]
        items = data.get("orders")
        if not isinstance(items, list) or any(not isinstance(row, dict) for row in items):
            raise WildberriesAPIError(200, endpoint, "data.orders must be an array of objects")
        if len(items) > limit:
            raise WildberriesAPIError(200, endpoint, "data.orders exceeds the requested page limit")

        currency = data.get("currency")
        if not isinstance(currency, str) or not currency.strip():
            raise WildberriesAPIError(200, endpoint, "data.currency must be a non-empty string")
        raw_snapshot = data.get("snapshotTime")
        try:
            normalized_snapshot, _ = self._validate_offset_datetime(
                raw_snapshot, "data.snapshotTime"
            )
        except ValueError as exc:
            raise WildberriesAPIError(
                200, endpoint, "data.snapshotTime must be an ISO-8601 datetime with timezone"
            ) from exc

        next_offset = offset + len(items) if items else None
        return OrderFeedPage(
            items=items,
            snapshot_time=normalized_snapshot,
            currency=currency.strip(),
            next_offset=next_offset,
            request=request_body,
        )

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
