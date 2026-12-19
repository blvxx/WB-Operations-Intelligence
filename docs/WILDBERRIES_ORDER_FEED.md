# Wildberries Order Feed contract

**Contract version:** 1.0.0  
**Reviewed:** 2026-12-18  
**State:** raw fetch + typed source landing supported; canonical normalization blocked

## Endpoint

- Method: `POST`
- URL: `https://seller-analytics-api.wildberries.ru/api/analytics/v1/order-feed`
- Token category: Analytics (Read Only is sufficient)
- Window: at most the last 31 days
- Row grain: one record is one item in one assembly order
- Selection: records are selected by current-status time, not creation time
- Refresh: real-time report
- Rate limit: one request per minute for Personal, Service and Base-with-secret; one request per three hours for Base

## Request and snapshot pagination

The request contains `selectedPeriod.start` and `selectedPeriod.end` as timezone-aware date-times, optional filters `nmIds`, `subjectIds`, `brandNames`, `tagIds`, and `pagination` with `offset` and `limit` (maximum 10,000).

The first request starts at offset 0 without `snapshotTime`. The response returns `data.snapshotTime`; every subsequent page in that same walk must send exactly that value and increase `offset`. Stop only after an empty `data.orders` array is returned. Start a new walk without a snapshot to retrieve a fresh view. Never auto-retry or parallelize a page walk.

Staging identity includes the response `snapshot_time` and `currency` in addition to the request and item records. This prevents identical first-page rows from different snapshots or monetary contexts from being collapsed into one stored page; fetch time and display notes remain excluded from page identity.

The fetch client verifies:
- ISO-8601 timestamps contain timezone offsets, with the same explicit offset on the requested period;
- start is no later than end;
- offset is a non-negative integer and limit is 1–10,000;
- a non-zero offset includes the previous `snapshotTime`;
- filter identifiers are positive, unique integers and stay within the documented list sizes;
- response `data.orders` is an array of objects, `data.currency` is non-empty, and `data.snapshotTime` is timezone-aware.

## Response fields

| Field | Meaning | Mapping boundary |
|---|---|---|
| `srid` | Order ID; links to other WB reports | Preserve as provider order identity |
| `nmId` | WB listing/item number | External product identifier |
| `chrtId` | WB size identifier | Separate external product-size identifier |
| `createdAt` | Order creation timestamp | Source event timestamp |
| `updatedAt` | Timestamp of current status | Current-state observation timestamp |
| `status` | `created`, `buyout`, `cancel`, `return`, `returnDefective` | Do not collapse into the smaller canonical status set |
| `cancelType` | Cancellation reason for `cancel` state | Preserve separately |
| `warehouseName`, `warehouseRegion` | Warehouse display / region text | Not stable warehouse identity |
| `isMp` | `true`: seller warehouse; `false`: WB warehouse | Warehouse type hint |
| `destinationCity`, `destinationDistrict` | Delivery destination | Geographic dimensions, not warehouse location |
| `sellerPrice` | Seller price after seller discount; excludes WB Club and B2B wholesale discounts | Keep raw; currency is response-level |
| `isB2b` | B2B order flag | Preserve as an order attribute |
| `data.currency` | Currency for all prices in the page | Required monetary provenance |
| `data.snapshotTime` | Snapshot used for consistent pagination | Required page-walk provenance |

Unknown fields must remain in the raw payload. The schema-drift report may expose field names, JSON types and coverage but must not expose values or order IDs.

## Typed source landing

Order Feed pages can be staged into two source-specific SQLite tables after the immutable raw page is stored:

- `wb_order_feed_snapshots` holds the account scope, page checksum, response snapshot, currency, selected period, offset/limit, fetch timestamp and landing-contract version.
- `wb_order_feed_items` holds the source row index, `srid`, `nmId`, `chrtId`, source timestamps, the unmodified provider status, warehouse/destination labels, boolean source flags, the JSON representation of `sellerPrice`, row validation state and the complete original item JSON.

Run:

```bash
wbops stage-wb --input data/wb-order-feed.json --account-scope seller-main
```

The account scope is a required non-secret alias (1–64 letters, digits, dot, underscore or hyphen). It is deliberately separate from API credentials and from provider IDs. The same raw checksum may be landed independently for more than one account scope.

A row is marked `validated` only when its required identifiers, timezone-aware timestamps and known provider status are structurally valid. Unknown status values, missing/invalid required identifiers or timestamps, invalid optional field types and invalid `sellerPrice` types are marked `quarantined`; the original row remains preserved. Unknown provider fields are retained in `raw_item_json`. No provider status is collapsed into the canonical order-status enum, and `sellerPrice` is never treated as settlement revenue.

The landing is idempotent on `(page_sha256, account_scope, row_index)`. The CLI result, `wbops status`, `GET /api/v1/source-staging`, `GET /api/v1/source-status` and the dashboard expose aggregate snapshot/row/validated/quarantined counts only; they never expose `srid`, provider IDs or raw items. It does not update canonical `orders`, `sales`, stock, KPIs or reconciliation. This is a typed source landing layer, not canonical business normalization.

## Why normalization remains blocked

- The canonical `orders` table stores only one current status and does not preserve the provider's status history, `cancelType`, `isB2b`, or current-status observation time.
- The canonical `sales` table represents purchase/return operations separately, while Order Feed is a mutable order lifecycle record. A buyout or return must not create duplicate financial facts without a reviewed event model.
- `sellerPrice` is not a final settlement amount. Its exact source meaning and currency must be preserved; do not silently copy it to canonical sales revenue.
- `warehouseName` is descriptive. `isMp` distinguishes warehouse type but does not supply a stable warehouse ID in the record.
- Each order must be joined through the account-scoped identity registry; `nmId`, `chrtId`, `srid`, and seller SKU remain separate namespaces.
- The report covers only 31 days. Long-term history requires regular exports and a persisted cursor/snapshot policy.

No Order Feed row is currently written to canonical `orders`, `sales`, inventory, or reconciliation tables.

## Official references

- [Order Feed guide, published 1 December 2026](https://dev.wildberries.ru/en/knowledge-base/articles/01a09d9e-4f79-7016-b641-0718252e6572)
- [Analytics API specification](https://dev.wildberries.ru/en/docs/openapi/analytics)
- [WB API release notes](https://dev.wildberries.ru/release-notes?id=556)
