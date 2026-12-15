# WB Operations Intelligence

**AI-powered E-commerce Operations & Analytics Platform**

A portfolio project blueprint for automating Wildberries seller operations: ingesting marketplace data, reconciling orders, sales and inventory, detecting operational anomalies, calculating business KPIs and preparing evidence-based reports.

> **Repository status — documentation bootstrap.** As of 15 December 2026, the `main` branch contains this README only. The application source code, database migrations, demo dataset, dashboard, API, tests and Docker configuration have not yet been committed to this repository. This document describes the intended product and architecture; it is not a claim that those components are currently runnable.

## Business objective

The intended system demonstrates an end-to-end operational workflow:

1. Retrieve data from official Wildberries APIs.
2. Normalize products, warehouses, orders, sales, returns and stock snapshots.
3. Calculate deterministic sales and inventory metrics.
4. Reconcile available source data and identify discrepancies without treating every difference as an error.
5. Detect stock risks, unusual sales changes, duplicate records and incomplete reporting periods.
6. Generate reports and present results in a Russian-language dashboard.
7. Optionally explain already calculated facts through an AI provider.

The core calculations must work without an LLM. AI is an explanation layer, not a source of KPI values.

## Intended architecture

| Layer | Planned technology | Responsibility |
|---|---|---|
| API | Python 3.11+, FastAPI, Pydantic | Validated REST endpoints and orchestration |
| Persistence | SQLAlchemy, SQLite for local demo, PostgreSQL for shared deployment | Normalized operational records and sync history |
| Analytics | Python, pandas, Plotly | KPI calculation, sales trends and inventory analysis |
| Dashboard | Streamlit | Operational overview, sales, inventory, reconciliation, AI analysis and reports |
| Marketplace integration | Official Wildberries API, HTTPX | Data retrieval, pagination, rate-limit and retry handling |
| AI | Provider abstraction, optional OpenAI API | Grounded explanations based on calculated metrics and detected issues |
| Delivery | Docker Compose, pytest, Ruff, GitHub Actions | Reproducible local startup and automated quality checks |

The intended local demonstration should include a clearly labelled **DEMO MODE** with synthetic data. It must not represent generated records as live Wildberries information.

## Data semantics and reconciliation rules

Orders, completed sales, returns, reservations, goods in transit and physical stock are separate business facts. They must not be added together or used as interchangeable metrics.

A stock balance cannot be reconciled with the simplified equation `opening stock - sales = closing stock` unless receipts, transfers, returns, reservations, goods in transit and snapshot timing are also accounted for. When required movement data is absent, the correct result is **insufficient data for reliable reconciliation**, not an invented discrepancy.

Every finding should expose its source, period, product, warehouse, observed values, calculation basis, severity, uncertainty and recommended verification step.

## Security and source boundaries

- Use only official Wildberries API endpoints documented for the relevant data category.
- Read the API token from the server-side `WB_API_TOKEN` environment variable only.
- Never commit `.env`, tokens, seller credentials or personal data.
- Do not expose secrets to Streamlit or browser-facing responses.
- Do not use scraping as a substitute for the official API.
- Keep synthetic demo data visibly separate from live provider data.
- Protect synchronization and configuration-changing endpoints before deployment.

No live Wildberries account is connected in this repository.

## Planned API surface

The design brief anticipates versioned endpoints for dashboard KPIs, products, sales, orders, returns, stock, discrepancies, synchronization, reconciliation, report generation and AI analysis. Exact request/response fields must be implemented against the actual data model and documented API methods; the routes are not present in the repository yet.

## Roadmap

- [ ] Commit the runnable project structure and dependency configuration.
- [ ] Implement normalized database models and migrations.
- [ ] Generate a deterministic synthetic dataset with at least 100 SKUs, 3 warehouses and 90 days of history.
- [ ] Implement metric calculations and reconciliation rules with explicit insufficient-data states.
- [ ] Add the FastAPI endpoints and the Streamlit dashboard.
- [ ] Implement report export and an offline Mock AI Provider.
- [ ] Add the official Wildberries provider only after verifying current methods, permissions, periods and rate limits.
- [ ] Add meaningful unit/integration tests, Docker Compose and CI.
- [ ] Capture screenshots from the actual running demo and document remaining limitations.

## Run status

There is no application startup command yet. `docker compose up --build`, `uvicorn` and `streamlit run` are not available from this repository until the implementation files are added.

## Maintainer

**Artem Kalinin** · [GitHub](https://github.com/blvxx) · [Repository](https://github.com/blvxx/WB-Operations-Intelligence)
