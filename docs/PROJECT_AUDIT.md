# WB Operations Intelligence — project audit

**Audit date:** 2026-12-19

## Current shape

A local-first MVP for marketplace operations analytics. It supports normalized CSV import, transactional SQLite storage, KPI/stock-risk calculations, inventory reconciliation, a Streamlit dashboard, read-only FastAPI endpoints and a read-only Wildberries export client. Raw API pages are staged in SQLite with checksum and provenance metadata. Order Feed, Statistics orders/sales and both current stock report sources also have account-scoped typed source landings; they remain separate from canonical analytics tables.

## Strengths

- Clear local-first boundary and synthetic demo dataset.
- Transactional CSV replacement validates input before replacing accepted data.
- Reconciliation explicitly distinguishes a verified balance from `not_verifiable` when movement coverage is incomplete.
- Raw API staging preserves source/request/fetch metadata and deduplicates repeated pages.
- Regression tests verify that raw staging and malformed API exports leave all canonical business tables and dataset provenance unchanged.
- `wbops staging` inspects bounded, source-filtered metadata without returning raw page items or payload JSON.
- `wbops wb-collect` runs bounded resumable page walks with token-specific pacing, persisted request timestamps and a page journal for crash-safe counters.
- Typed Order Feed, Statistics and stock landing tables retain source identifiers and metrics, account scope, page checksum, validation counts and row-level quarantine without canonical writes.
- The dashboard and read-only source-status endpoint distinguish canonical dataset origin, raw API staging and the not-yet-implemented provider normalizer.
- A machine-readable Wildberries mapping contract v1.0.0 records candidate fields, blocked mappings and required canonical-model changes.
- SQLite backup/restore uses the online backup API, validates integrity and required tables, preserves raw staging pages, refuses overwrite, and writes to a new path.
- Dedicated Windows CI exercises the backup/restore tests as well as Linux coverage.
- Read-only API client keeps the token in the local environment.

## Gaps and risks

1. **Canonical API ingestion remains incomplete:** all four provider families now have typed source landings, but none populate canonical orders/sales/physical stock.
2. **Collection boundaries:** bounded serial pagination, cursor persistence and static token-specific pacing are implemented. Automatic Retry-After/backoff, scheduled synchronization and freshness alerts remain unimplemented.
3. **Reconciliation completeness:** source movement coverage must be verified for the exact date/SKU/warehouse scope; snapshots alone cannot prove a discrepancy.
4. **Accounting boundaries:** commissions, logistics, taxes, storage, penalties and payouts are not fully modelled; sales KPIs are not final accounting totals.
5. **User visibility:** addressed by the source-state panel and `GET /api/v1/source-status`; freshness currently reports fetch time, not proof of source-side update time.
6. **Operational recovery:** backup/restore is local and non-destructive, but it is not an off-site retention policy or managed backup schedule.
7. **Production claims:** read-only API calls and CI validation do not prove a deployed service or a continuously synchronized seller account.

## Priority

Typed source landings and a resumable, bounded read-only collector now cover Order Feed, Statistics orders/sales and WB/seller stock reports. The collector persists request starts and cursor state, rate-limits serial calls and deduplicates replayed page checksums. Next, add Retry-After-aware backoff and freshness/partial-sync alerts. Canonical mapping remains blocked until status, product/warehouse identity, currency and quantity semantics are approved and fixture-backed.
