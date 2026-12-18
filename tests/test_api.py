from __future__ import annotations

import asyncio

import httpx

from wbops import api


def _run_requests(app, requests_to_make):
    async def execute():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            responses = []
            for method, path in requests_to_make:
                responses.append(await client.request(method, path))
            return responses

    return asyncio.run(execute())


def test_read_only_api_health_analytics_and_staging_routes(monkeypatch):
    monkeypatch.setattr(api, "init_db", lambda: None)
    monkeypatch.setattr(api, "get_summary", lambda: {
        "gross_sales": 1200.0,
        "returns_amount": 200.0,
        "net_sales": 1000.0,
    })
    monkeypatch.setattr(api, "get_daily_sales", lambda: [
        {"date": "2026-12-16", "net_sales": 700.0},
        {"date": "2026-12-17", "net_sales": 300.0},
    ])
    monkeypatch.setattr(api, "get_stock_risks", lambda: [
        {"sku": "DEMO-001", "warehouse": "Коледино", "available": 12, "risk_level": "low"}
    ])
    monkeypatch.setattr(api, "get_reconciliation", lambda: {
        "status": "verified",
        "reconciliation_passed": False,
        "discrepancy_count": 1,
        "not_verifiable_count": 0,
        "rows": [{"sku": "DEMO-001", "difference": -2, "status": "discrepancy"}],
    })
    monkeypatch.setattr(api, "get_staging_summary", lambda: {
        "page_count": 2,
        "record_count": 4,
        "last_fetched_at": "2026-12-17T10:00:00+00:00",
        "by_source": [],
    })
    monkeypatch.setattr(api, "get_source_status", lambda: {
        "canonical_dataset": {"status": "normalized", "origin": "synthetic_demo"},
        "raw_api_staging": {"status": "staged_not_normalized", "page_count": 2},
        "normalization": {"contract_version": "1.0.0", "implementation_state": "not_implemented"},
    })
    monkeypatch.setattr(api, "get_schema_drift", lambda **kwargs: {
        "source_filter": kwargs.get("source"),
        "sources": [{"source": "wildberries_statistics_sales", "status": "review_required"}],
    })

    health, summary, daily, risks, reconciliation, staging, source_status, source_schema = _run_requests(
        api.app,
        [
            ("GET", "/health"),
            ("GET", "/api/v1/summary"),
            ("GET", "/api/v1/sales/daily"),
            ("GET", "/api/v1/stock-risks"),
            ("GET", "/api/v1/reconciliation"),
            ("GET", "/api/v1/source-staging"),
            ("GET", "/api/v1/source-status"),
            ("GET", "/api/v1/source-schema?source=wildberries_statistics_sales"),
        ],
    )

    assert health.status_code == 200
    assert health.json() == {
        "status": "ok",
        "service": "wb-operations-intelligence",
    }
    assert summary.status_code == 200
    assert summary.json()["net_sales"] == 1000.0
    assert daily.status_code == 200
    assert len(daily.json()) == 2
    assert risks.status_code == 200
    assert risks.json()[0]["risk_level"] == "low"
    assert reconciliation.status_code == 200
    assert reconciliation.json()["status"] == "verified"
    assert reconciliation.json()["reconciliation_passed"] is False
    assert reconciliation.json()["discrepancy_count"] == 1
    assert staging.status_code == 200
    assert staging.json()["page_count"] == 2
    assert staging.json()["record_count"] == 4
    assert source_status.status_code == 200
    assert source_status.json()["canonical_dataset"]["origin"] == "synthetic_demo"
    assert source_status.json()["normalization"]["contract_version"] == "1.0.0"
    assert source_schema.status_code == 200
    assert source_schema.json()["sources"][0]["status"] == "review_required"


def test_analytics_api_is_read_only(monkeypatch):
    monkeypatch.setattr(api, "init_db", lambda: None)
    monkeypatch.setattr(api, "get_staging_summary", lambda: {})
    summary, staging_write, source_status_write, schema_write = _run_requests(
        api.app,
        [
            ("POST", "/api/v1/summary"),
            ("POST", "/api/v1/source-staging"),
            ("POST", "/api/v1/source-status"),
            ("POST", "/api/v1/source-schema"),
        ],
    )
    assert summary.status_code == 405
    assert staging_write.status_code == 405
    assert source_status_write.status_code == 405
    assert schema_write.status_code == 405



def test_schema_drift_api_rejects_invalid_filters_with_422(monkeypatch):
    monkeypatch.setattr(api, "init_db", lambda: None)
    invalid_source, invalid_page_limit, invalid_record_limit = _run_requests(
        api.app,
        [
            ("GET", "/api/v1/source-schema?source=unknown"),
            ("GET", "/api/v1/source-schema?page_limit=501"),
            ("GET", "/api/v1/source-schema?records_per_page=0"),
        ],
    )
    assert invalid_source.status_code == 422
    assert invalid_page_limit.status_code == 422
    assert invalid_record_limit.status_code == 422
