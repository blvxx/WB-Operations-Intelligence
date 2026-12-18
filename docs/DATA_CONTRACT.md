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

## Raw API staging

Wildberries API JSON exports can be preserved separately in the local `api_staging_pages` table. This is a raw staging layer only: it does not convert provider values into the canonical tables. The API response's `quantity`, status, identifiers and money fields must be interpreted using the exact endpoint contract and token category before normalization. The staging SHA-256 identifies the stable page identity (source + request parameters + item records), excluding fetch time and display notes so a later retrieval of the same page remains idempotent. The original raw payload, UTC-normalized `fetched_at` and request metadata preserve provenance.

Staged pages are deduplicated by checksum and remain separate from the normalized sales, orders, stock snapshots and inventory movements. Regression tests snapshot every canonical table and dataset metadata before and after staging, and verify that malformed API exports cannot change the accepted dataset. Staging metadata is exposed through `GET /api/v1/source-staging`; raw payloads are not exposed through the API.

## Important boundaries

The normalized contract is an internal canonical format. It is not a claim that Wildberries exports use these exact headers or semantics. The versioned provider mapping boundary is documented separately in [Wildberries normalization contract v1.0.0](WILDBERRIES_NORMALIZATION_V1.md). It identifies candidate fields and blocked mappings; it does not enable ingestion. A future WB provider adapter must map official response fields to this contract and preserve source identifiers, source timestamps, currency, report periods and ingestion metadata.


The raw staging boundary rejects common credential-field aliases, non-standard JSON NaN/Infinity values, files larger than 100 MiB and pages larger than 250,000 records. It does not expose raw payloads through the HTTP API.

The reconciliation API separates two meanings:
- `status` says whether the source scope is verifiable (`not_verifiable`, `partially_verifiable`, or `verified`).
- `reconciliation_passed` is `true` only when every required pair can be checked and all pairs balance; it is `false` when a discrepancy or unverifiable pair exists, and `null` when the source is globally insufficient for reconciliation.
