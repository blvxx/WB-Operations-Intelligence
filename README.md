# WB Operations Intelligence

[Русская версия](README.ru.md)

**A local-first operations analytics MVP for marketplace sellers and e-commerce teams.**

WB Operations Intelligence turns normalized orders, sales, returns, stock snapshots and inventory movements into transparent operational metrics, stock-risk signals and a verifiable inventory reconciliation report.

> **Current status: runnable local MVP / synthetic demo + transactional CSV import + read-only Wildberries API exports + checksum-addressed raw staging and typed source landings in SQLite.** Order Feed, Statistics orders/sales and WB/seller stock reports can be projected into account-scoped typed source tables. These tables preserve provider-native meanings and are not canonical order, sales or physical-stock data. Scheduled API synchronization and canonical provider mapping are not implemented. Demo records are synthetic. Do not treat demo values as marketplace facts.

[![CI](https://github.com/blvxx/WB-Operations-Intelligence/actions/workflows/ci.yml/badge.svg)](https://github.com/blvxx/WB-Operations-Intelligence/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Architecture

![WB Operations Intelligence data flow](docs/operations-pipeline.svg)

## What works now

- Deterministic 30-day synthetic dataset with 10 SKUs and 3 warehouses.
- Normalized CSV import with validation and transactional replacement of the previous dataset.
- SQLite storage and dataset provenance metadata.
- Sales KPIs: gross sales, returns, net sales, sold / returned units and order statuses.
- Stock coverage signals based on the last 14 days of sales.
- Inventory reconciliation: opening stock + receipts + returns + transfers in - sales - transfers out - write-offs = expected closing stock. The API separates source verifiability from balance: `reconciliation_passed` is true only when every required pair is checkable and balanced.
- Explicit `not_verifiable` result when the source manifest does not confirm complete movements or two stock snapshots are unavailable.
- Streamlit dashboard and read-only FastAPI endpoints.
- Read-only Wildberries API client for one-page orders, sales/returns and current stock exports; token stays in the local environment.
- `wbops wb-collect` runs bounded, sequential page walks with persisted cursors, per-token pacing, up to three total attempts for HTTP 429 / 5xx, `Retry-After` support and a SQLite-persisted retry deadline, resumable checkpoints and checksum-backed page journaling.
- Idempotent `wbops stage-wb` command that stores immutable raw export pages in SQLite with SHA-256, source, request parameters and fetch time; pass `--account-scope` to also create a typed, source-native landing for Statistics and stock rows.
- `wbops staging` lists staged-page metadata by source (request parameters, fetch/import times, row count and SHA-256) without printing raw order, sales or stock records.
- Order Feed pages are landed into `wb_order_feed_snapshots` and `wb_order_feed_items` with a required non-secret account scope. Provider status values and money remain source-native; unknown statuses and malformed required fields are quarantined while the raw page is preserved.
- Statistics orders/sales and WB/seller warehouse stock pages can be landed into `wb_source_landing_pages` and `wb_source_landing_rows`. Statistics timestamps retain the documented Moscow-time source string; stock `quantity` and transit metrics remain separate and never become canonical `on_hand` automatically.
- The Streamlit dashboard shows source-native aggregate stock summaries for the latest complete WB / seller warehouse collection by local account scope. Full totals are withheld when typed rows are quarantined, item/warehouse keys repeat, page/landing counters drift, or a newer incomplete query exists. WB buyer-available quantity and seller-report quantity remain separate; offset collection is explicitly not an atomic physical-stock snapshot.
- The dashboard and `GET /api/v1/source-status` distinguish synthetic data, CSV imports, raw API staging, typed landings, canonical tables and missing data. Typed landing diagnostics expose aggregate validated/quarantined counts only; they never expose order IDs, seller identifiers or raw items. Collection health also reports the latest run per source, partial/interrupted/stalled states and last-success freshness without exposing query parameters or account aliases. The default 24-hour stale threshold is an operational heuristic, not a Wildberries SLA.
- Bounded schema-drift diagnostics compare observed raw API field names and JSON types with the documented source contract; no raw values are returned.
- Account-scoped product / warehouse identifier registries preserve provider IDs without conflating seller articles, NM IDs, size IDs, barcodes or warehouse display names.
- Regression tests prove that raw API staging and malformed exports cannot mutate accepted canonical tables or dataset provenance.
- Docker Compose, a pytest regression suite and GitHub Actions CI on Python 3.11 / 3.12.

The synthetic demo intentionally includes one controlled stock difference so the reconciliation workflow has something to detect.

## Run locally

Requires Python 3.11+.

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
wbops demo
streamlit run app.py
```

Open the dashboard at http://localhost:8501 (Streamlit's default). To start the read-only API in another terminal:

```bash
uvicorn wbops.api:app --reload
```

API docs: http://127.0.0.1:8000/docs

## Import a CSV dataset

A ready-to-run example is in [examples/sample_csv](examples/sample_csv).

```bash
wbops ingest --directory examples/sample_csv
wbops status
wbops reconcile
wbops risks
```

Every import directory must contain these UTF-8 CSV files:

| File | Required fields |
|---|---|
| `products.csv` | `sku,name,category` |
| `sales.csv` | `record_id,occurred_at,sku,warehouse,operation,quantity,amount` |
| `orders.csv` | `order_id,created_at,sku,warehouse,quantity,unit_price,status` |
| `stock_snapshots.csv` | `sku,warehouse,snapshot_date,on_hand` |
| `inventory_movements.csv` | `movement_id,occurred_at,sku,warehouse,movement_type,quantity` |

Optional stock fields: `reserved`, `in_way_to_client`, `in_way_from_client`. Dates use ISO-8601; snapshot dates use YYYY-MM-DD. `operation` is `sale` or `return`; movement types are `receipt`, `sale`, `return`, `transfer_in`, `transfer_out`, `writeoff`. See [the data contract](docs/DATA_CONTRACT.md).

### Manifest and reconciliation safety

Add a `manifest.json` beside the CSV files:

```json
{
  "source_kind": "csv",
  "source_label": "Seller export · December",
  "inventory_movements_complete": false
}
```

Set `inventory_movements_complete` to `true` only when the movement export covers every stock-changing event for the reconciliation period, including receipts, sales, returns, transfers and write-offs. Without that explicit declaration, reconciliation is marked **not verifiable**. Stock snapshots and sales alone cannot prove a discrepancy.

Import is transactional: invalid input is rejected before the existing dataset is replaced. Fractional quantities, booleans in numeric fields and duplicate source IDs are rejected; malformed CSV headers and ragged rows are not silently accepted.

## SQLite backup and restore

Create a consistent snapshot while the local application is running:

```bash
wbops backup --output backups/wbops-2026-12-17.db
```

Restore a verified snapshot into a **new database path**:

```bash
wbops --db data/wbops-restored.db restore --input backups/wbops-2026-12-17.db
wbops --db data/wbops-restored.db status
```

Both commands use SQLite's online backup API and run `PRAGMA integrity_check`. The destination must not already exist; existing database or backup files are never overwritten. The copy is published only after the temporary snapshot passes integrity and required-table checks. Raw API staging pages are preserved along with canonical analytics data. Review the restored database before manually switching an application to it; this command does not replace the live database automatically. See the full [local database operations runbook](docs/OPERATIONS.md) for a restore drill and off-site backup limitations.

## Docker Compose

```bash
docker compose up --build
```

- Dashboard: http://localhost:8501
- API: http://localhost:8000/docs
- SQLite database: `./data/wbops.db`

Load demo data once before opening the dashboard:

```bash
docker compose run --rm api wbops demo
```

Both containers use the same local `./data` volume. The API is read-only in this MVP.

## Official Wildberries API adapter (read-only)

A first read-only adapter is now included. It reads `WB_API_TOKEN` from the local environment and can fetch one page of Statistics orders, Statistics sales/returns, current WB-warehouse stock, or current seller-warehouse stock. Raw pages can be printed or exported locally as JSON.

See [Wildberries API setup, token scopes, rate limits and data boundaries](docs/WILDBERRIES_API.md). The adapter does not normalize pages into the canonical analytics tables.

Typed source landing is opt-in for Statistics and stock exports, and required for Order Feed. The account scope is a stable local alias, not a seller ID or API token:

```bash
# Order Feed: raw page + typed snapshot and item rows
wbops stage-wb --input data/wb-order-feed.json --account-scope seller-main

# Statistics orders or sales/returns
wbops stage-wb --input data/wb-orders.json --account-scope seller-main
wbops stage-wb --input data/wb-sales.json --account-scope seller-main

# Current WB-warehouse or seller-warehouse stock report
wbops stage-wb --input data/wb-stocks.json --account-scope seller-main
```

The typed landing preserves the raw page and adds row-level validation state. Statistics fields retain the source date/last-change strings and separate `srid`, `saleID`, seller article and WB item identifiers. Stock rows retain `warehouseId`, source `quantity`, and WB transit metrics in separate columns; the quantity is never mapped to canonical physical `on_hand`. Missing/invalid required identifiers, timestamps or metrics and invalid field types are quarantined, not coerced. The legacy Statistics and stock sources remain raw-only when `--account-scope` is omitted; Order Feed always requires it.

These are typed source projections, not canonical business normalization. They do not write to `orders`, `sales`, `stock_snapshots`, KPIs or reconciliation. `wbops status`, `GET /api/v1/source-staging`, `GET /api/v1/source-status` and the dashboard expose aggregate counts and freshness only; identifiers and raw rows are never returned. The collection-health summary marks page-budget exhaustion as partial, pauses/stalled cursors and interrupted runs as warnings, and completed runs as stale after the configurable 24-hour heuristic. It is not a provider SLA. Queries and seller aliases are not returned. Main Reports are preliminary operational data and must not be used as final accounting totals. Physical stock reconciliation still requires complete movement data.

## External identifier registry

Canonical model v2 adds account-scoped product and warehouse crosswalks. Product IDs
(`supplierArticle`, `nmId`, `chrtId`, barcode) are stored as distinct namespaces;
warehouse IDs are scoped by WB vs seller warehouse type. Existing identifiers cannot
silently be reassigned to another SKU or canonical warehouse. Barcode strings retain
leading zeroes, and re-imports keep mappings for SKUs that remain in the dataset.

The registry is a prerequisite for normalization, not a normalizer. Raw provider pages
remain staged separately, and no WB API rows are promoted into canonical sales, orders
or stock facts yet.

Register and resolve mappings locally:

```bash
wbops identity product-add --identifier-type nm_id --identifier-value 123456 --sku SKU-001 --account-scope seller-main --source manual
wbops identity product-resolve --identifier-type nm_id --identifier-value 123456 --account-scope seller-main
wbops identity warehouse-add --warehouse-type wb --provider-warehouse-id 77 --canonical-warehouse Kol-edino --account-scope seller-main --source manual
wbops identity status
```

Use a stable non-secret `--account-scope` alias for each seller account. Conflicts are rejected;
the CLI never silently remaps an existing external ID.

## Provider schema drift

Inspect up to 50 recent staged pages per source and sample at most 5,000 records per page:

```bash
wbops schema-drift
wbops schema-drift --source wildberries_statistics_sales --page-limit 100 --records-per-page 10000
```

The report lists documented fields not observed in the sample, unknown field names and JSON type variations. It never includes values or raw identifiers. A bounded sample is explicitly marked incomplete; field absence is observational only, not treated as a required-field failure. Unknown fields remain in the raw payload and are not normalized automatically.

## API

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Service health |
| GET | `/api/v1/summary` | KPI summary |
| GET | `/api/v1/sales/daily` | Daily net sales |
| GET | `/api/v1/stock-risks` | Stock coverage signals |
| GET | `/api/v1/reconciliation` | Inventory reconciliation |
| GET | `/api/v1/source-staging` | Aggregate raw-page staging counts and freshness |
| GET | `/api/v1/source-status` | Canonical dataset origin, raw-page state and normalization status |
| GET | `/api/v1/source-schema` | Bounded field-name / JSON-type drift diagnostics; no raw values |

## Runtime data flow

```text
CSV exports / synthetic demo
          |
          v
  schema + quality validation
          |
          v
     SQLite storage
          |
    +-----+----------------+
    |                      |
    v                      v
KPI / reconciliation   FastAPI read API
    |
    v
Streamlit dashboard
```

See [architecture notes](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md).

## Data semantics and limitations

- All demo records are synthetic and generated locally with a fixed seed.
- Revenue is computed as sale amounts minus return amounts. Taxes, commission, logistics, storage fees, penalties and payout reconciliation are not yet modeled.
- Available stock is a simple signal: on-hand minus reserved and in-way-to-client quantities. It is not a replacement for the seller cabinet's authoritative availability calculation.
- Days of cover uses average gross sold units over 14 calendar days. The 7-day threshold is a review heuristic, not an automatic replenishment recommendation.
- A stock difference is meaningful only when source snapshots and the full movement ledger cover the same period and SKU / warehouse scope.
- The read-only WB provider can fetch one page from the documented endpoints, but it does not yet normalize or synchronize API data into SQLite. The repository does not request, store or commit seller tokens.

## Development

```bash
pip install -e ".[dev]"
ruff check src tests app.py
pytest
```

## Next milestone

The next stage is a normalization and staging layer for the raw WB pages: source IDs, report windows, warehouse semantics, idempotent imports and visible sync completeness. Then add scheduled synchronization and, separately, finance / realization reports using the correct token category. The core analytics must remain usable without a live token.

## Maintainer

**Artem Kalinin** · [GitHub](https://github.com/blvxx) · [Repository](https://github.com/blvxx/WB-Operations-Intelligence)


### Raw staging integrity

Staging limits exports to 100 MiB and pages to 250,000 records, rejects non-standard JSON NaN/Infinity and common credential aliases (including API-key and access-token naming variants), and checks the source type before processing. The SHA-256 identity is based on source + request parameters + item records; for Order Feed it also includes response snapshot time and currency, because these define the consistent page walk and monetary context. Fetching the same provider page again at a later time does not create a duplicate. The first stored raw payload and its fetch provenance remain unchanged.


### Verification

Latest CI on Python 3.11 and 3.12: **177 tests passed on each version**, Ruff clean. The suite also covers rate-limit-aware retry state, interrupted/resumed collection, page-budget warnings and stale-data detection. SQLite backup/restore passes on Windows. See [CI runs](https://github.com/blvxx/WB-Operations-Intelligence/actions).


## Collection journal integrity audit

The read-only collection audit checks that persisted cursor counters agree with the
page journal, every journal entry matches its raw staging metadata, saved payloads
still reproduce their SHA-256 page identity, and adjacent pages form a continuous
cursor chain. It is available through:

```bash
wbops collection-audit
wbops collection-audit --source wildberries_statistics_orders
```

The same aggregate-only report is available from `wbops status`, the dashboard source
details, and `GET /api/v1/collection-audit`. The report does not expose account
aliases, query parameters, checksums, or seller payloads. It does not invent an
expected marketplace-wide total where the API provides none, and it does not claim
that mutable stock offset pages form one atomic snapshot.
