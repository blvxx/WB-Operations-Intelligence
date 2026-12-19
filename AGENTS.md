# AGENTS.md — WB Operations Intelligence

Read this guide before editing code. This is a local-first marketplace operations analytics MVP, not a production accounting system or automated seller-account manager.

## First reads

1. `README.md` and `README.ru.md` — capabilities, supported import contract and limitations.
2. `CONTRIBUTING.md` and `SECURITY.md` — data, API and contribution rules.
3. `docs/ARCHITECTURE.md`, `docs/DATA_CONTRACT.md`, `docs/WILDBERRIES_API.md`, `docs/OPERATIONS.md` and `docs/ROADMAP.md`.
4. The selected `src/wbops/` module and its matching tests.
5. `pyproject.toml`, `docker-compose.yml` and the relevant workflow under `.github/workflows/`.

## Architecture map

- `src/wbops/`: Python package, CLI, canonical models, validation, imports, SQLite persistence, reconciliation, read-only API client and FastAPI endpoints.
- `src/wbops/staging.py`: immutable raw API page staging, credential checks, source fingerprints and metadata listing.
- `src/wbops/order_feed_staging.py`: account-scoped typed Order Feed landing and quarantine; this is source staging only and must not write canonical business tables.
- `src/wbops/source_landing.py`: typed source landing for Statistics orders/sales and WB/seller stock reports; preserves provider-native field meanings and quarantines malformed rows.
- `src/wbops/collection.py`: bounded serial pagination, token-specific pacing, cursor state, checksum page journal and aggregate collection status.
- `src/wbops/collection_audit.py`: read-only audit of query metadata, page checksums, raw-stage consistency, cursor chains and persisted counters; reports aggregate codes only.
- `src/wbops/identity.py`: account-scoped product/warehouse identifier crosswalk registration, conflict checks and lookup.
- `src/wbops/schema_drift.py`: bounded report-only inspection of staged provider field names and JSON types; never emit payload values.
- `src/wbops/backup.py`: integrity-checked SQLite online backup and restore to a new path.
- `app.py`: Streamlit dashboard.
- `examples/sample_csv/`: synthetic/contract fixtures for normalized imports.
- `docs/`: data contract, architecture, API setup, operations, roadmap and operational boundaries.
- `tests/`: unit, integration and failure-path tests.

## Commands

Python 3.11+.

```bash
python -m pip install -e ".[dev]"
ruff check src tests app.py
pytest
wbops demo
streamlit run app.py
uvicorn wbops.api:app --reload
```

CSV import and analysis:

```bash
wbops ingest --directory examples/sample_csv
wbops status
wbops reconcile
wbops risks
```

Raw provider staging and metadata-only inspection:

```bash
wbops stage-wb --input data/wb-sales.json
wbops stage-wb --input data/wb-order-feed.json --account-scope seller-main
wbops stage-wb --input data/wb-orders.json --account-scope seller-main
wbops stage-wb --input data/wb-stocks.json --account-scope seller-main
wbops wb-collect --source wildberries_statistics_orders --date-from "2026-12-01T00:00:00" --account-scope seller-main --token-type personal --max-pages 20
wbops staging --source wildberries_statistics_sales --limit 50
wbops collection-audit
wbops status
```

Local SQLite backup and non-destructive restore:

```bash
wbops backup --output backups/wbops-backup.db
wbops --db data/wbops-restored.db restore --input backups/wbops-backup.db
wbops --db data/wbops-restored.db status
```

The restore target must be a new path. Review the restored database before manually switching an application to it. See `docs/OPERATIONS.md` for the restore drill and off-site backup limitations.

Use `.env.example` for local configuration. Never commit `WB_API_TOKEN`, seller exports, generated databases or customer records.

## Data and reconciliation invariants

- Demo rows are synthetic. Do not mix them with a seller's real exports or present them as marketplace facts.
- CSV import is validated and transactional: invalid input must not replace the last accepted dataset.
- Keep source provenance, request/fetch time and stable page identity for provider staging.
- Do not conflate `supplier_article`, `nm_id`, `chrt_id`, barcode or warehouse display names. Register external IDs in the account-scoped crosswalks; never silently reassign a known ID.
- `account_scope` is a non-secret local alias. Never store a WB token or credential in identity metadata.
- Schema-drift output may contain field names, coverage counts and JSON types only. Do not expose source values or treat undocumented fields as canonical mapping instructions.
- Keep sampling limits explicit; never label a truncated or empty scan as a complete schema check.
- Raw WB API pages in SQLite staging are not canonical sales/orders/stock rows. Staging is not synchronization.
- Typed source landing tables preserve provider-native identifiers, timestamps, statuses, prices and stock metrics only. They are not canonical orders, sales or physical stock.
- Statistics Main Reports are preliminary. Keep `srid` and `saleID` separate; do not infer sale/return direction from an identifier prefix, and do not treat `forPay` or `priceWithDisc` as final settlement amounts.
- Statistics dates retain the documented Moscow-time source strings; do not silently relabel them as UTC.
- Stock `quantity` is source availability, not canonical `stock_snapshots.on_hand`. WB `inWayToClient` / `inWayFromClient` remain separate transit metrics. Never coerce these into physical stock.
- Unknown field values and invalid required rows remain in raw payload / quarantine. Typed landing must never write canonical business tables or enable KPI/reconciliation calculations.
- The WB adapter and `wbops wb-collect` are read-only. Collect pages serially; never parallelize requests or exceed the documented static interval for the declared token type.
- Collection progress is scoped by source, non-secret account alias and exact query. Re-running the same query resumes; `--restart` resets only its collection journal, not raw staging pages. Public status must select the latest query per source without exposing query parameters, hashes or account aliases.
- Persist request-start time before every network call. Keep page-level checksum journaling so a crash after staging but before cursor checkpoint cannot double-count a replay.
- Keep the collection audit read-only: compare cursor counters to page journal totals, raw staging metadata and recomputed page identities; validate provider cursor markers and journal continuity. Never infer a provider-wide total where none is supplied, and never describe mutable stock offset pages as an atomic snapshot.
- Keep Order Feed `snapshotTime` identical across all offsets; stop/quarantine the walk if the provider returns a changed snapshot. Stop Statistics if its cursor repeats or moves backwards.
- In `wbops wb-collect`, retry only HTTP 429 and 5xx (three total attempts maximum); parse `Retry-After`, enforce the documented token/method interval before every attempt, and persist the next retry deadline with the cursor. Do not retry timeouts, transport failures or other 4xx responses automatically.
- The WB adapter and `wbops wb-collect` must not add order edits, supplies, pricing writes, campaign changes or other seller-side effects.
- A stock balance is verifiable only when the source manifest confirms complete movements for the matching SKU/warehouse/time scope. If source coverage is incomplete, preserve `not_verifiable`; never infer a confirmed discrepancy from snapshots and sales alone.
- Reconciliation uses the documented movement equation. Keep sales, returns, receipts, transfers and write-offs distinct.
- API pages, aggregate status and dashboard metrics must not expose tokens or raw credential material. Collection health must distinguish partial, paused, stalled, in-progress/interrupted and stale completed runs. The 24-hour stale threshold is an operational heuristic, never a provider SLA; freshness is based on the latest successfully staged page, not on successful normalization.
- Staging metadata inspection may return source, request parameters, UTC timestamps, row count and SHA-256, but must never expose `items` or `payload_json`.
- Backup files may contain commercially sensitive seller data. Keep them outside Git and public issues. Backup/restore must use a new destination path, validate SQLite integrity and required tables, and never replace the live database automatically.
- Keep dates/timezones, quantity semantics, returns, status groups and monetary formulas explicit.
- No live API/network tests in ordinary CI. Use fixtures and mocks; live tests must be opt-in and explicitly authorized.

## Change rules

- Add tests for malformed headers/rows, duplicate IDs, fractional/negative quantities, missing fields, incomplete source coverage and rollback behavior when relevant.
- Update both English and Russian READMEs when public behavior changes.
- Update the data contract and architecture docs whenever canonical fields or reconciliation semantics change.
- Do not claim final accounting totals, full stock reconciliation, scheduled sync or production deployment without supporting evidence.
- Preserve read-only behavior and safe failure defaults.
