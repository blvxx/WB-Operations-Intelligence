# WB Operations Intelligence — project audit

**Audit date:** 2026-12-18

## Current shape

A local-first MVP for marketplace operations analytics. It supports normalized CSV import, transactional SQLite storage, KPI/stock-risk calculations, inventory reconciliation, a Streamlit dashboard, read-only FastAPI endpoints and a read-only Wildberries export client. Raw API pages can be staged in SQLite with checksum and provenance metadata, but they are not yet normalized into the canonical analytics tables.

## Strengths

- Clear local-first boundary and synthetic demo dataset.
- Transactional CSV replacement validates input before replacing accepted data.
- Reconciliation explicitly distinguishes a verified balance from `not_verifiable` when movement coverage is incomplete.
- Raw API staging preserves source/request/fetch metadata and deduplicates repeated pages.
- Regression tests verify that raw staging and malformed API exports leave all canonical business tables and dataset provenance unchanged.
- `wbops staging` inspects bounded, source-filtered metadata without returning raw page items or payload JSON.
- SQLite backup/restore uses the online backup API, validates integrity and required tables, preserves raw staging pages, refuses overwrite, and writes to a new path.
- Dedicated Windows CI exercises the backup/restore tests as well as Linux coverage.
- Read-only API client keeps the token in the local environment.

## Gaps and risks

1. **API staging is not ingestion:** raw WB pages remain staged JSON; mapping into canonical sales, orders and stock tables is not implemented.
2. **One-page scope:** pagination/cursors, rate-limit handling and scheduled synchronization are not a complete ingestion workflow.
3. **Reconciliation completeness:** source movement coverage must be verified for the exact date/SKU/warehouse scope; snapshots alone cannot prove a discrepancy.
4. **Accounting boundaries:** commissions, logistics, taxes, storage, penalties and payouts are not fully modelled; sales KPIs are not final accounting totals.
5. **User visibility:** the dashboard still needs a clear source-state panel distinguishing synthetic data, imported CSV, staged API pages, normalized records and missing data.
6. **Operational recovery:** backup/restore is local and non-destructive, but it is not an off-site retention policy or managed backup schedule.
7. **Production claims:** read-only API calls and CI validation do not prove a deployed service or a continuously synchronized seller account.

## Priority

First turn the raw staging layer into a tested, versioned normalization contract. Then implement bounded pagination/cursor behavior, retain explicit data completeness states, and add operator-grade backup/freshness procedures.
