from __future__ import annotations

from fastapi.testclient import TestClient

from wbops import api


def test_read_only_api_health_and_analytics_routes(monkeypatch):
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
        "discrepancy_count": 1,
        "not_verifiable_count": 0,
        "rows": [{"sku": "DEMO-001", "difference": -2, "status": "discrepancy"}],
    })

    with TestClient(api.app) as client:
        health = client.get("/health")
        summary = client.get("/api/v1/summary")
        daily = client.get("/api/v1/sales/daily")
        risks = client.get("/api/v1/stock-risks")
        reconciliation = client.get("/api/v1/reconciliation")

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
    assert reconciliation.json()["discrepancy_count"] == 1


def test_analytics_api_is_read_only(monkeypatch):
    monkeypatch.setattr(api, "init_db", lambda: None)
    with TestClient(api.app) as client:
        response = client.post("/api/v1/summary")
    assert response.status_code == 405
