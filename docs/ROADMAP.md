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

- [ ] Review current official Wildberries API methods, scopes and data semantics
- [ ] Add a mock provider with contract tests
- [ ] Add a token-based provider that reads secrets only from environment / secret manager
- [ ] Persist source IDs, report IDs, source timestamps and sync windows
- [ ] Add pagination, rate-limit backoff, retry policy and idempotent upserts
- [ ] Add data freshness and partial-sync warnings
- [ ] Map only fields that are documented and available for the granted token scopes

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
