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
- `wbops.analytics` is a small public facade.
- `wbops.api` exposes read-only JSON endpoints.
- `app.py` renders the Streamlit dashboard.
- `wbops.cli` is the operational entry point.

## Data flow and integrity

1. A source bundle is validated before any existing rows are deleted.
2. All data tables and metadata are inserted inside one SQLite transaction.
3. Reconciliation compares the earliest and latest stock snapshots for each SKU / warehouse.
4. Only complete movement ledgers may produce a verified reconciliation result.
5. The expected closing quantity is calculated from typed stock movements; sales records alone are not substituted for a movement ledger.

## Deliberate limitations

- SQLite is suitable for the single-user local MVP. Multi-user concurrency and hosted deployment require a managed database and authentication.
- API endpoints are read-only; ingestion is performed using the local CLI.
- The API provider, authentication, rate limiting, pagination and scheduled sync are not implemented.
- Revenue currently excludes fees, logistics, storage, penalties, taxes and payout adjustments.
- Stock cover is a heuristic, not an automatic procurement decision.
