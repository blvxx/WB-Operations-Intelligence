# Wildberries normalization contract v1.0.0

**Status:** specification only — no provider page is normalized into canonical business tables yet.  
**Reviewed:** 2026-12-18  
**Machine-readable definition:** [contracts/wildberries-normalization-v1.json](../contracts/wildberries-normalization-v1.json)

## Purpose

This contract defines the boundary between checksum-addressed raw Wildberries API pages and the project's canonical sales, orders and stock tables. It does not claim that provider field names or semantics are interchangeable with the internal CSV contract.

The contract intentionally marks all four currently staged endpoint families as **blocked for automatic normalization**. That is a deliberate data-quality rule, not an unfinished green checkbox. A page may be safely preserved in raw staging while still being unsuitable for a canonical KPI.

## Status vocabulary

| State | Meaning |
|---|---|
| `candidate` | A plausible field mapping exists, but it is not enabled for writes. |
| `provenance_only` | Keep the source value for cursors and traceability; it is not a business fact. |
| `preserve_raw_value` | Keep the field in the source payload until a stable canonical meaning is approved. |
| `blocked` | The endpoint cannot populate canonical tables without additional mapping or model work. |

Unknown fields remain in the immutable raw payload. Unknown enum values, missing identifiers and ambiguous money/quantity values must not be silently coerced.

## Source boundaries

### Statistics orders and sales (legacy operational reports)

The official Main Reports documentation describes one row per order item and one row per purchase/return item. It also labels these reports preliminary, recommends `srid` for order identification, documents a conditional 80,000-row cap for cursor-style collection, and says data is retained for no more than 90 days. The sales report explicitly warns that `forPay` and `priceWithDisc` use simplified calculations and recommends realization details for accurate financial calculations.

These feeds do not directly satisfy the current canonical model:

- `isCancel` alone cannot distinguish all canonical order states (`new`, `processing`, `delivered`, `cancelled`, `returned`).
- `saleID` and `srid` have different roles. Do not use an order identifier as a sale-row identifier.
- Do not infer sale/return direction from an undocumented identifier prefix.
- Do not write `forPay` or `priceWithDisc` as final sales amounts.
- `supplierArticle`, `nmId`, `chrtId` and `barcode` are distinct identifiers and need a product crosswalk.
- `warehouseName` is a display value; do not treat it as a stable warehouse key.
- Money fields require seller currency and an approved business definition before conversion to `unit_price` or `amount`.

WB has announced `POST /api/analytics/v1/order-feed` as a replacement for the legacy Statistics orders and sales methods. The old methods continue to work, but WB says they will be disabled in the future and will announce the date separately. A long-lived ingestion engine should therefore evaluate Order Feed before implementing a production sync around the legacy methods.

### WB warehouse stock report

`POST /api/analytics/v1/stocks-report/wb-warehouses` returns one row per item size and WB warehouse. Its `quantity` field is explicitly the quantity available for customers to add to their cart; `inWayToClient` and `inWayFromClient` are separate transit metrics.

None of these values may be copied into `stock_snapshots.on_hand`. The canonical table currently means physical on-hand quantity and does not have a metric dimension for buyer availability and transit. The current report also describes inventory for the current day; `fetched_at` is provenance and must not automatically be treated as the source's effective snapshot time.

### Seller warehouse stock report

`POST /api/analytics/v1/stocks-report/seller-warehouses` returns one row per item size and seller warehouse. The response includes item, size and warehouse identifiers and a `quantity` value. The current model still needs an explicit effective-snapshot policy, product and warehouse crosswalks, and confirmation of how the seller-warehouse quantity should be represented before it can populate physical on-hand snapshots.

## Canonical mapping gates

Normalization remains blocked until all these conditions are met:

1. Product identifiers (`supplierArticle`, `nmId`, `chrtId`, `barcode`) are stored in a namespaced crosswalk.
2. Warehouse identity is stable and separates WB warehouses from seller warehouses; names are labels, not primary keys.
3. Order lifecycle states can be mapped without inventing `delivered` or `processing`.
4. Sales/return direction is backed by an explicit documented field rule and fixtures.
5. Amount and currency semantics are approved. Preliminary operational prices are not final accounting values.
6. Stock metric type and effective snapshot time are explicit.
7. Every canonical row retains provider source, source row ID, page checksum, fetched time, event time/report window and contract version.
8. Contract fixtures cover missing fields, unknown enum values, duplicate IDs, changed fields and valid endpoint examples.

## Versioning

- A change to field meaning, canonical target, identity strategy, currency, time semantics or stock metric requires a contract version change.
- Additive provider fields may be retained in raw payloads without changing the canonical contract.
- Unknown fields are not a reason to discard a raw page; they are a reason to avoid silently normalizing it.
- Reprocessing the same raw page must be idempotent and traceable to the exact contract version used.

## Official references

- [WB API — Main Reports](https://dev.wildberries.ru/en/docs/openapi/reports): endpoints, row grain, 80,000-row cursor limit, retention, preliminary status and price caveats.
- [WB API — Inventory history](https://dev.wildberries.ru/en/knowledge-base/articles/019ef14c-c72d-717a-9fc2-b0b2f361dc80/inventory-history): quantity semantics, current-day scope, warehouse grouping and refresh characteristics.
- [WB API — Order Feed migration announcement](https://dev.wildberries.ru/en/forum/topics/2497/rn-order-feed-in-wb-api): legacy endpoints continue to work but are planned for future deactivation; Order Feed is the announced replacement.
