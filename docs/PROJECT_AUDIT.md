# WB Operations Intelligence — project audit

**Audit date:** 2026-12-19

## Current shape

A local-first MVP for marketplace operations analytics. It supports normalized CSV import, transactional SQLite storage, KPI/stock-risk calculations, inventory reconciliation, a Streamlit dashboard, read-only FastAPI endpoints and a read-only Wildberries export client. Raw API pages are staged in SQLite with checksum and provenance metadata. Order Feed additionally has an account-scoped typed source landing; it remains separate from canonical analytics tables.

## Strengths

- Clear local-first boundary and synthetic demo dataset.
- Transactional CSV replacement validates input before replacing accepted data.
- Reconciliation explicitly distinguishes a verified balance from `not_verifiable` when movement coverage is incomplete.
- Raw API staging preserves source/request/fetch metadata and deduplicates repeated pages.
- Regression tests verify that raw staging and malformed API exports leave all canonical business tables and dataset provenance unchanged.
- `wbops staging` inspects bounded, source-filtered metadata without returning raw page items or payload JSON.
- Order Feed has separate snapshot/item landing tables with account scope, page checksum, currency, selected period, provider status and row-level quarantine.
- The dashboard and read-only source-status endpoint distinguish canonical dataset origin, raw API staging and the not-yet-implemented provider normalizer.
- A machine-readable Wildberries mapping contract v1.0.0 records candidate fields, blocked mappings and required canonical-model changes.
- SQLite backup/restore uses the online backup API, validates integrity and required tables, preserves raw staging pages, refuses overwrite, and writes to a new path.
- Dedicated Windows CI exercises the backup/restore tests as well as Linux coverage.
- Read-only API client keeps the token in the local environment.

## Gaps and risks

1. **Canonical API ingestion remains incomplete:** Order Feed has a typed source landing, but it does not populate canonical orders/sales. Statistics and stock feeds remain raw-only.
2. **One-page scope:** pagination/cursors, rate-limit handling and scheduled synchronization are not a complete ingestion workflow.
3. **Reconciliation completeness:** source movement coverage must be verified for the exact date/SKU/warehouse scope; snapshots alone cannot prove a discrepancy.
4. **Accounting boundaries:** commissions, logistics, taxes, storage, penalties and payouts are not fully modelled; sales KPIs are not final accounting totals.
5. **User visibility:** addressed by the source-state panel and `GET /api/v1/source-status`; freshness currently reports fetch time, not proof of source-side update time.
6. **Operational recovery:** backup/restore is local and non-destructive, but it is not an off-site retention policy or managed backup schedule.
7. **Production claims:** read-only API calls and CI validation do not prove a deployed service or a continuously synchronized seller account.

## Priority

The first typed source landing is implemented for Order Feed, with immutable raw provenance and quarantine. Next, add replay-safe page-walk tracking and source-specific typed landing for Statistics/stock only after their field semantics are verified; canonical mapping remains blocked until status, product, warehouse, currency and quantity rules have fixtures.
