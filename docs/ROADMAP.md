# Roadmap

## Phase 1 — runnable local MVP

- [x] Deterministic synthetic demo dataset
- [x] Normalized CSV ingestion and validation
- [x] SQLite persistence and source metadata
- [x] Sales and order KPI calculations
- [x] Stock coverage signals
- [x] Explicitly gated inventory reconciliation
- [x] FastAPI read endpoints
- [x] Streamlit dashboard
- [x] Docker Compose and CI tests

## Phase 2 — source adapters

- [x] Review current official Wildberries API methods, token scopes and data semantics
- [x] Add mocked HTTP contract tests for the provider client
- [x] Add a read-only token-based client for Statistics orders / sales and Analytics WB / seller stock endpoints
- [x] Add one-page CLI exports to local JSON without storing the token
- [x] Add generic checksum-addressed raw API page staging with source, request and fetch provenance
- [x] Add a source-status panel and read-only API endpoint separating synthetic/CSV canonical data from raw API staging
- [x] Define a machine-readable Wildberries normalization contract v1.0.0; runtime mapping intentionally remains blocked
- [x] Add account-scoped product and warehouse identifier crosswalks, with safe CLI registration / lookup and conflict detection
- [x] Add bounded schema-drift diagnostics for staged provider fields, JSON types and scan completeness
- [x] Add an account-scoped typed source landing for Order Feed snapshots and items, linked to immutable raw page checksums; quarantine unknown statuses and malformed rows without canonical writes.
- [x] Add source-specific typed landings for Statistics orders/sales and WB/seller stock reports; preserve source identifiers and Moscow-time strings, keep money/availability semantics source-native, quarantine malformed rows and do not write canonical tables.
- [x] Persist account-scoped source, exact query/report window, cursor, request/fetch timestamps and raw page checksums in SQLite.
- [x] Add bounded serial pagination for Statistics orders/sales, Order Feed and both stock reports; persist a page journal so replay after interruption does not double-count pages.
- [x] Apply documented static request spacing by token type, pause on API failures and resume from the last confirmed cursor; stop on stalled/backward cursors or an Order Feed snapshot change.
- [x] Add bounded HTTP 429 / 5xx retries with delta-seconds / HTTP-date `Retry-After`, exponential fallback, per-token interval enforcement and a persisted retry deadline for crash-safe resume.
- [x] Add per-source latest-run health, page-budget/paused/stalled/interrupted warnings and stale-data detection based on last successful staging timestamp; expose only aggregates and make the 24-hour default an explicit operational heuristic.
- [x] Add a read-only collection journal audit for page/raw metadata agreement, payload checksum integrity, cursor-chain continuity and persisted counter consistency; do not infer unavailable provider totals.
- [ ] Map only documented fields with explicit warehouse, currency and report-period semantics after the v1 contract gates are satisfied

## Operations and recovery — P0 (in progress)

- [x] Add verified SQLite online backup and non-destructive restore commands.
- [x] Test backup/restore round-trip for canonical data and raw API staging (Linux Python 3.11/3.12 CI passed; Windows validation is added as a dedicated job in this PR).
- [x] Document a separate-storage backup policy and operator restore drill.

## Phase 3 — operations and finance

- [ ] Sales / returns / orders reconciliation by source report period
- [ ] Marketplace fees, logistics, storage and penalties
- [ ] Payout and finance report reconciliation
- [ ] Warehouse, product and date filters
- [ ] Import audit log and downloadable discrepancy report

## Phase 4 — forecasting and productization

- [ ] Forecast demand with rolling backtests and baseline comparison
- [ ] Reorder suggestions with lead time, safety stock and minimum order quantities
- [ ] User-defined thresholds and category policies
- [ ] PostgreSQL deployment profile, authentication and role separation
- [ ] Scheduled sync, alerting and operational monitoring

A roadmap checkbox is marked only after the feature exists in the repository and a reproducible check supports it.
