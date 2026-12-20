# WB Operations Intelligence — development plan

**Plan date:** 2026-12-19

## P0 — make current data state trustworthy

- [x] Add a clear source-status panel in Streamlit and `GET /api/v1/source-status`: synthetic, CSV import, raw API staged, normalized or missing. The panel keeps raw staging separate from canonical records.
- [x] Add a CLI command to inspect staged provider pages by source, request parameters, fetch time and checksum. `wbops staging` is bounded to 1–500 results and omits raw items/payload JSON.
- [x] Verify staging deduplication for identical pages and safe separation for different parameters/date ranges.
- [x] Add failure tests proving malformed CSV/API payloads cannot replace accepted canonical data. CSV validation is transactional; regression tests now compare every canonical table and dataset metadata before/after valid raw staging and malformed API input.
- [x] Add an operator backup/restore drill for SQLite and document the retention boundary. Backup uses SQLite Online Backup API; restore writes only to a new path and validates integrity and required tables.
- [x] Add Windows coverage for the backup/restore test module.

## P1 — normalize Wildberries staging

- [x] Define a machine-readable v1.0.0 mapping contract for orders, sales/returns and both stock exports. It is specification-only; all automatic normalization gates remain blocked until the listed identity, status, currency and inventory metric semantics are resolved.
- [x] Add an account-scoped typed landing for Order Feed snapshots and items, linked to raw page checksums; preserve provider-native status and price fields and quarantine unknown/malformed rows without canonical writes.
- [x] Add account-scoped product and warehouse crosswalk tables, conflict-safe registration/lookup helpers, first/last-seen provenance and regression tests. This is canonical model v2; source normalization remains blocked until mappings are populated and semantics are verified.
- [ ] Preserve raw page bytes/hash alongside normalized records for traceability.
- [x] Add bounded, report-only schema diagnostics for unknown fields, unobserved documented fields and non-null JSON type variations. Incomplete samples are marked; absence is not treated as a required-field error.
- [x] Add typed source landings for Statistics orders/sales and WB/seller stock reports. The projections preserve `srid` / `saleID`, Moscow-time source strings, source financial fields and buyer-available/transit quantity metrics; invalid rows are quarantined and canonical tables remain untouched.
- [x] Add a local read-only stock-summary view for completed WB / seller warehouse collections. Publish full totals only when cursor, raw staging, typed landing and row counts agree; withhold totals for quarantined rows, duplicate item/warehouse keys or a newer incomplete query. Keep source quantities out of canonical physical on-hand and KPI tables.
- [ ] Normalize only after mapping rules and timestamp/quantity semantics are documented.
- [ ] Reconcile normalized totals against the raw-page source manifest.

## P2 — bounded API collection

- [x] Implement serial pagination/cursor handling for Statistics orders/sales, Order Feed and both stock reports, with a 1–500 page budget per invocation.
- [x] Respect documented static request intervals by token category; the collector stores request-start timestamps before network I/O and waits only for the remaining interval after resume.
- [x] Persist source/account/query window, cursor, last request/fetch time and raw page checksum. A page journal makes a replay safe if the process stops after raw staging but before cursor update.
- [x] Pause on API failures, resume from the last confirmed cursor, and detect backward/repeated cursors or changed Order Feed snapshots.
- [x] Add bounded HTTP 429 / 5xx retries (three attempts maximum), parse both `Retry-After` formats, apply token-specific pacing to every attempt and persist the retry deadline so restarts cannot retry early.
- [x] Keep API calls read-only and tests fixture/mock based by default.

## P3 — operational analytics quality

- [ ] Expand reconciliation coverage tests for partial periods, transfers, returns, write-offs and missing opening/closing snapshots.
- [x] Add per-source collection health and data-freshness warnings: partial page walks, paused/stalled cursors, likely interrupted runs and completed runs older than the 24-hour operational threshold. Keep the summary aggregate-only and explicitly separate source fetch freshness from normalization (which remains unimplemented).
- [x] Add a read-only collection audit for journal counters, raw staging metadata, recomputed page checksums, API cursor markers and continuity between consecutive pages. Provider-wide totals remain unasserted when unavailable.
- [ ] Add KPI formula documentation for sales, returns, stock cover and risk signals.
- [ ] Clearly mark non-accounting estimates and source limitations in dashboard exports.
- [ ] Add health/readiness and structured logs without exposing tokens or raw customer records.

## Explicit non-goals until separately approved

No seller-side write operations, automated orders/supplies, price changes, advertising control, multi-tenant SaaS or broad scheduled collection without an explicit product and security review.

**Definition of done:** every canonical metric is traceable to a versioned source mapping, import/sync is idempotent, reconciliation never overstates source completeness, and API access remains read-only.
