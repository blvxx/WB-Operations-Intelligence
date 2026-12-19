# Normalized data contract

The ingestion layer accepts one directory containing five UTF-8 CSV files and an optional `manifest.json`. CSV headers are case-sensitive and use the exact names shown below. One import replaces the previous dataset inside a single SQLite transaction.

## Required files

### products.csv

| Field | Type | Meaning |
|---|---|---|
| sku | string | Stable product identifier used across all tables |
| name | string | Display name |
| category | string | Product category |

### sales.csv

| Field | Type | Meaning |
|---|---|---|
| record_id | string | Unique operation identifier |
| occurred_at | ISO-8601 datetime | Operation timestamp |
| sku | string | Product identifier |
| warehouse | string | Warehouse identifier / normalized name |
| operation | sale / return | Whether amount and quantity are sold or returned |
| quantity | positive integer | Units in this operation |
| amount | non-negative decimal | Gross operation amount in the same currency |

Return values are stored as positive amounts and subtracted when calculating net sales. Currency is assumed to be RUB for display in the demo; an explicit currency dimension is required before mixing sources.

### orders.csv

`order_id,created_at,sku,warehouse,quantity,unit_price,status`

Allowed statuses: `new`, `processing`, `delivered`, `cancelled`, `returned`.

### stock_snapshots.csv

Required: `sku,warehouse,snapshot_date,on_hand`.

Optional: `reserved,in_way_to_client,in_way_from_client`. All quantities are non-negative integers. Snapshots must be comparable across the same warehouse and SKU scope.

### inventory_movements.csv

`movement_id,occurred_at,sku,warehouse,movement_type,quantity`

Allowed movement types:

- `receipt`
- `sale`
- `return`
- `transfer_in`
- `transfer_out`
- `writeoff`

Quantities are always positive. The movement type determines the sign in reconciliation.

## Manifest

Example:

```json
{
  "source_kind": "csv",
  "source_label": "Seller export · December",
  "inventory_movements_complete": false
}
```

`inventory_movements_complete` defaults to `false`. Set it to `true` only if every stock-changing event in the snapshot interval is present for every imported SKU / warehouse, with matching identifiers and time boundaries. A `true` value is an operator assertion, not an automatic guarantee: verify it against the source system before relying on reconciliation.

## Validation

- Product SKUs and record IDs must be unique.
- Every referenced SKU must exist in `products.csv`.
- Quantities must be positive for events and non-negative for stock fields.
- Money values must be non-negative.
- Dates must be ISO-8601.
- Unknown operation, movement or order status values are rejected.
- Invalid input is rejected before the existing dataset is deleted.

## External identifier crosswalks

The SQLite schema includes two mapping registries. They are lookup metadata, not normalized business facts:

- `product_identifiers` maps a provider namespace and external value to a canonical SKU.
  Supported namespaces are `supplier_article`, `nm_id`, `chrt_id` and `barcode`.
- `warehouse_identifiers` maps a provider warehouse ID plus warehouse type (`wb` or
  `seller`) to the canonical warehouse label used by the analytics model. Display names
  and region labels are descriptive fields, never identity keys.

Every mapping is scoped by a required `account_scope`: a stable, non-secret local alias
such as `seller-main`. Never use an API token, password or other credential as the scope.
The same external value may exist in different account scopes or identifier namespaces.

Mapping helpers reject unknown SKUs, unsupported namespaces and attempts to reassign an
existing provider identifier to another SKU or canonical warehouse. Repeated observations
retain first-seen provenance and advance last-seen provenance only for newer observations.
Barcode values are stored as text so leading zeroes are preserved. When a CSV dataset is
replaced, product mappings for SKUs still present are retained; mappings for removed SKUs
are pruned in the same transaction. Warehouse mappings remain scoped independently.

These registries provide the missing identity storage boundary, but they do not enable
automatic Wildberries normalization. Provider gates remain blocked until each account's
mappings and source-specific status, financial, currency and stock semantics are verified.
The read-only source-status endpoint reports registry counts only, never identifier values.

## Raw API staging

Wildberries API JSON exports can be preserved separately in the local `api_staging_pages` table. This is a raw staging layer only: it does not convert provider values into the canonical tables. The API response's `quantity`, status, identifiers and money fields must be interpreted using the exact endpoint contract and token category before normalization. The staging SHA-256 identifies the stable page identity (source + request parameters + item records), excluding fetch time and display notes so a later retrieval of the same page remains idempotent. The original raw payload, UTC-normalized `fetched_at` and request metadata preserve provenance.

Staged pages are deduplicated by checksum and remain separate from the normalized sales, orders, stock snapshots and inventory movements. Regression tests snapshot every canonical table and dataset metadata before and after staging, and verify that malformed API exports cannot change the accepted dataset. Staging metadata is exposed through `GET /api/v1/source-staging`; raw payloads are not exposed through the API.

Order Feed has an additional typed source-landing projection. The immutable raw page remains the source of truth; `wb_order_feed_snapshots` records account scope, snapshot time, currency, selected period, pagination and contract version, while `wb_order_feed_items` stores typed source fields plus the untouched item JSON. Rows with unknown provider statuses or malformed required fields are quarantined. This layer is not the canonical `orders` or `sales` model and is excluded from all existing KPI and reconciliation queries. Aggregate landing counts, validation totals and freshness are visible via `wbops status`, `GET /api/v1/source-staging`, `GET /api/v1/source-status` and the dashboard; identifiers and raw rows are not exposed. Use `wbops stage-wb --input <file> --account-scope <non-secret-alias>` for Order Feed exports.

## Typed source landings for Statistics and stock reports

The legacy operational reports and current stock reports can also be projected into source-specific typed rows. This step is opt-in: pass a stable non-secret account alias to `wbops stage-wb`:

```bash
wbops stage-wb --input data/wb-orders.json --account-scope seller-main
wbops stage-wb --input data/wb-sales.json --account-scope seller-main
wbops stage-wb --input data/wb-stocks.json --account-scope seller-main
```

Without `--account-scope`, these four source types remain raw-only. Order Feed continues to require the account scope.

The shared source landing tables are:

- `wb_source_landing_pages`: source, page checksum, account scope, fetch time, row count, validation counts and landing version.
- `wb_source_landing_rows`: source-native typed identifiers, timestamps, boolean attributes, warehouse labels, source quantity metrics, financial source fields, row validation state and complete `raw_item_json`.

Statistics `srid`, `saleID`, seller article, `nmId` and barcode remain separate. `date` and `lastChangeDate` are stored as source strings; do not silently rewrite the documented Moscow-time source clock. Price-like values are retained as provider-native metrics without assigning a currency or turning `forPay` / `priceWithDisc` into final revenue. The direction of a sales/return record is not inferred from the `saleID` prefix.

Stock `quantity` is stored as the source availability metric, not as `stock_snapshots.on_hand`. WB `inWayToClient` and `inWayFromClient` remain separate transit metrics. `warehouseId` is preserved as an external identifier; warehouse names and regions are descriptive labels.

Rows with missing/invalid required identifiers, timestamps or metrics and invalid field types are quarantined. The original source row is retained. The projection does not write to canonical `orders`, `sales`, `stock_snapshots`, `inventory_movements`, KPIs or reconciliation. Aggregate landing counts and freshness are exposed through `wbops status`, `GET /api/v1/source-staging`, `GET /api/v1/source-status` and the dashboard; external IDs and raw row values are never exposed.

## Provider schema diagnostics

`wbops schema-drift` and `GET /api/v1/source-schema` compare bounded samples of
staged provider records with the documented `field_rules` for each source. The report
contains field names, per-field record/page coverage, JSON-type counts, fields not
observed in the sample and undocumented fields. It never emits raw field values.

Sampling is bounded per source by page count and records per page. The response exposes
`sampling_complete`; when a limit truncates the scan, status is `sampling_incomplete`
rather than a false "stable" result. Field absence is observational only because some
provider fields vary by report scope. Multiple non-null JSON types for one field and
undocumented field names require review, but they do not enable or block normalization
by themselves. Raw pages remain immutable and unknown fields are preserved.

## Important boundaries

The normalized contract is an internal canonical format. It is not a claim that Wildberries exports use these exact headers or semantics. The versioned provider mapping boundary is documented separately in [Wildberries normalization contract v1.0.0](WILDBERRIES_NORMALIZATION_V1.md). It identifies candidate fields and blocked mappings; it does not enable ingestion. A future WB provider adapter must map official response fields to this contract and preserve source identifiers, source timestamps, currency, report periods and ingestion metadata.


The raw staging boundary rejects common credential-field aliases, non-standard JSON NaN/Infinity values, files larger than 100 MiB and pages larger than 250,000 records. It does not expose raw payloads through the HTTP API.

The reconciliation API separates two meanings:
- `status` says whether the source scope is verifiable (`not_verifiable`, `partially_verifiable`, or `verified`).
- `reconciliation_passed` is `true` only when every required pair can be checked and all pairs balance; it is `false` when a discrepancy or unverifiable pair exists, and `null` when the source is globally insufficient for reconciliation.
