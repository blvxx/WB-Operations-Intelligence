# Architecture

## Current MVP

```text
Synthetic demo / normalized CSV bundle
                 |
                 v
        Validation boundary
      schema / dates / SKU refs
                 |
                 v
       Transactional SQLite load
                 |
       +---------+----------+
       |                    |
       v                    v
 KPI + stock signals   Movement reconciliation
       |                    |
       +---------+----------+
                 |
          Read-only API
                 |
          Streamlit UI
```

## Modules

- `wbops.demo` creates deterministic synthetic source data.
- `wbops.ingest` validates normalized datasets and atomically replaces the SQLite dataset.
- `wbops.db` owns the schema, provenance metadata and query layer.
- `wbops.source_status` reports canonical table counts and origin separately from raw provider staging.
- `wbops.identity` maintains account-scoped product and warehouse crosswalks with conflict-safe upserts.
- `wbops.schema_drift` compares bounded staged-page samples against documented provider field names and JSON types without exposing raw values.
- `wbops.analytics` is a small public facade.
- `wbops.api` exposes read-only JSON endpoints, including `/api/v1/source-status`.
- `app.py` renders the Streamlit dashboard.
- `wbops.cli` is the operational entry point.

## Data flow and integrity

1. A source bundle is validated before any existing rows are deleted.
2. All normalized data tables and metadata are replaced inside one SQLite transaction; integer counts are parsed exactly, with no truncation of fractional quantities.
3. Raw API staging is append-only and idempotent by stable page identity; it is deliberately separate from normalized business facts.
4. Source status reports canonical CSV/demo facts and raw provider pages as separate layers. A staged page is never counted as a normalized provider record.
5. The source-status API and dashboard expose canonical model version, identity-registry counts and runtime normalization state.
6. The source-schema API and CLI report unknown fields, unobserved documented fields and JSON type variations. Incomplete samples are explicitly marked; diagnostics never normalize records.
7. Product and warehouse identifiers are resolved through account-scoped crosswalks; display labels are never external identity keys.
8. Reconciliation compares the earliest and latest stock snapshots for each SKU / warehouse.
9. Only complete movement ledgers may produce a verifiable comparison.
10. The expected closing quantity is calculated from typed stock movements; sales records alone are not substituted for a movement ledger. API `status` describes whether the source scope is verifiable; `reconciliation_passed` separately indicates whether all comparable pairs balance.

## Deliberate limitations

- SQLite is suitable for the single-user local MVP. Multi-user concurrency and hosted deployment require a managed database and authentication.
- API endpoints are read-only; ingestion is performed using the local CLI.
- A read-only Wildberries provider client is implemented for one-page fetches from Statistics orders / sales and Analytics stock endpoints. It reads `WB_API_TOKEN` from the process environment.
- Raw API pages can be exported to JSON and preserved in a checksum-addressed staging table. The hash identifies source + request + items (not fetch time). Normalization into business facts, persistent cursors, automated pagination orchestration, scheduled sync and centralized rate-limit scheduling are not implemented.
- The CLI does not store or log the token. Token-specific permissions and request intervals remain the operator's responsibility.
- Revenue currently excludes fees, logistics, storage, penalties, taxes and payout adjustments.
- Stock cover is a heuristic, not an automatic procurement decision.
