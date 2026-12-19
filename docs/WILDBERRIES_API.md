# Wildberries API adapter

## Scope

The current adapter is read-only. It performs one API request per CLI invocation and writes the returned raw page to stdout or a local JSON file. It does not import provider data into the normalized SQLite tables yet.

The token is read from the `WB_API_TOKEN` environment variable. The token is never written to the repository, database, JSON export, or error message. Do not send it in chat or add it to source files.

## Token categories

Wildberries separates API data by token category:

- **Statistics** — Main Reports orders and sales / returns.
- **Analytics** — current WB-warehouse stock reports.
- **Personal / Service** — seller-warehouse stock reports.

Use a token that has the required scope for the exact method. A token can work for one method and return 403 for another. See the [official WB guide to data sources and token categories](https://dev.wildberries.ru/en/knowledge-base/articles/01a1fb6d-7f3e-7ccc-ad39-bf4794eafc37/where-to-find-data-in-wb-api-analytics-and-reports).

## Configure the token locally

Windows PowerShell:

```powershell
$env:WB_API_TOKEN = "paste-your-token-in-this-local-terminal"
```

macOS / Linux:

```bash
export WB_API_TOKEN="paste-your-token-in-this-local-terminal"
```

The token is process-local in these examples. Do not commit it, put it in a command-line argument, screenshot it, or write it into a support log. The repository ignores `.env` and `data/`.

## Read one page

Statistics Main Reports:

```bash
wbops wb-orders --date-from "2026-12-17T00:00:00" --output data/wb-orders.json
wbops wb-sales --date-from "2026-12-17T00:00:00" --output data/wb-sales.json
```

Current stock at WB warehouses (Analytics token):

```bash
wbops wb-stocks --output data/wb-stocks.json
```

Current stock at seller warehouses (Personal / Service token):

```bash
wbops seller-stocks --output data/seller-stocks.json
```

Use `--nm-id 123456` one or more times to filter stock results by WB item ID. The stocks commands support `--limit` and `--offset`; when a full page is returned, the JSON output includes `next_offset`.

The orders and sales commands perform one request only. With the default `--flag 0`, when the response reaches the 80,000-row cap, the output includes `next_date_from`. Use that exact value as the next `--date-from` in a later invocation. An empty response means there is no further page. `--flag 1` filters by the order / sale date instead of the last-change timestamp; it is not the incremental cursor mode.

If `--output` is omitted, JSON is printed to stdout. Order and sales exports are raw source data: keep them local and review them before sharing.

## Resumable page collection

Use `wbops wb-collect` when you need more than one page. It collects serially, stages every page immediately, and persists the cursor after each page. The `--max-pages` limit applies to one invocation; reaching it returns `status=limit_reached` with the next cursor already stored.

Statistics orders:

```bash
wbops wb-collect \
  --source wildberries_statistics_orders \
  --date-from "2026-12-01T00:00:00" \
  --account-scope seller-main \
  --token-type personal \
  --max-pages 20
```

Statistics sales/returns:

```bash
wbops wb-collect \
  --source wildberries_statistics_sales \
  --date-from "2026-12-01T00:00:00" \
  --account-scope seller-main \
  --token-type personal \
  --max-pages 20
```

Order Feed (the collector keeps the same `snapshotTime` across the page walk and stops only after an empty `orders` page):

```bash
wbops wb-collect \
  --source wildberries_analytics_order_feed \
  --start "2026-12-18T00:00:00+03:00" \
  --end "2026-12-19T00:00:00+03:00" \
  --account-scope seller-main \
  --token-type service \
  --limit 500 \
  --max-pages 20
```

WB warehouse stock or seller warehouse stock:

```bash
wbops wb-collect \
  --source wildberries_analytics_wb_warehouses \
  --account-scope seller-main \
  --token-type personal \
  --limit 250000 \
  --max-pages 10

wbops wb-collect \
  --source wildberries_analytics_seller_warehouses \
  --account-scope seller-main \
  --token-type service \
  --limit 250000 \
  --max-pages 10
```

Supported `--token-type` values are `personal`, `service`, `base_with_secret` and `base`. This flag is used to calculate the documented pacing interval; it does not grant token permissions. The actual `WB_API_TOKEN` still needs the required API category/scope. Select the value that matches the actual token type, not merely the requested method.

The collector honours the documented request spacing: Statistics orders (one minute for Personal / Service / Base-with-secret; three hours for Base), Statistics sales (one minute; two hours for Base), Order Feed (one minute; three hours for Base), and Stocks Reports (20 seconds; Base is not supported). The last request start is persisted before network I/O. If a process is interrupted and you rerun the same source, account scope and query, the collector waits only for the remaining interval and resumes from the last saved cursor. It does not make parallel requests.

The cursor rules are source-specific:
- Statistics uses the returned `lastChangeDate` as the next `dateFrom` cursor when `flag=0`; `flag=1` is a date filter and does not provide an incremental cursor.
- Order Feed reuses one response `snapshotTime` and increases `offset` until an empty page is returned.
- Stocks Reports use sequential `offset` pages. These are current-stock reports, not a versioned inventory snapshot; the source can change while a multi-page walk is in progress.

The default page budget is 10; `--max-pages` accepts 1–500. Rerunning the same command resumes. Use `--restart` only to deliberately reset the progress journal for that exact query; the raw checksum-addressed pages remain stored and can still be deduplicated. The page journal makes a replay safe if a process stops after raw staging but before cursor update, so collection counters are not incremented twice for the same page checksum.

After all permitted attempts fail, the run pauses and preserves its last confirmed cursor. The retry deadline is saved in SQLite, so rerunning the same query waits until both the provider's `Retry-After` deadline and the documented token/method interval have elapsed. Non-retryable errors and timeouts pause without automatic retry; the last confirmed cursor remains intact. `wbops status` and the dashboard show collection progress as aggregate counts only.

`wbops wb-collect` performs only read operations. It does not create supplies, change prices, update orders or write anything to the seller account.

## Preserve an export in the local staging layer

After fetching a page to a local JSON file, preserve it for investigation without interpreting provider-specific fields:

```bash
wbops wb-sales --date-from "2026-12-17T00:00:00" --output data/wb-sales.json
wbops stage-wb --input data/wb-sales.json
wbops status
```

The staging table is `api_staging_pages`. The SHA-256 is calculated from the stable page identity (source, request parameters and item records), excluding fetch time and display notes. Downloading the same page again later therefore returns `already_staged` and does not create another row; the original payload and first fetch time remain stored. Staging rejects malformed source metadata, mismatched row counts, timezone-naive fetch timestamps, non-finite JSON numbers, common credential aliases and oversized exports. The read-only `GET /api/v1/source-staging` endpoint exposes aggregate page / record counts and latest fetch time, never raw page contents. `GET /api/v1/source-status` also reports the canonical dataset origin and makes the raw-not-normalized state explicit.

Inspect individual staged-page metadata locally without printing raw provider records:

```bash
wbops staging --source wildberries_statistics_sales --limit 50
```

The `--source` filter is optional; `--limit` accepts 1–500 (default 100). Each result shows the source, request parameters, UTC fetch/import timestamps, row count and page SHA-256. The command intentionally omits `items` and `payload_json`; treat request parameters and checksums as local operational metadata and do not post exports or database contents publicly.

Raw orders and sales can contain sensitive commercial information. Keep the SQLite database and JSON exports on the seller's local machine, outside version control, and do not attach them to public issues.

## Rate limits and time boundaries

Direct one-page CLI exports do not auto-paginate or retry. `wbops wb-collect` retries HTTP 429 and 5xx responses for up to three total attempts. It parses `Retry-After` as either delta-seconds or an HTTP date; when no usable header is present, it applies bounded exponential backoff (1, 2 seconds, capped at 30 seconds). The documented token/method interval is still enforced before every attempt. Requests remain serial. Timeouts, transport failures and other 4xx responses are not automatically retried. Rate limits vary by method and token category. The official docs currently specify:

- Main Report orders: Personal / Service / Base with secret — one request per minute; Base — one request per three hours.
- Main Report sales: Personal / Service / Base with secret — one request per minute; Base — one request per two hours.
- WB warehouse Stocks Report: three requests per minute, with a 20-second interval and one-request burst.
- Seller warehouse Stocks Report: three requests per minute, with a 20-second interval and one-request burst.

Do not run commands in a tight loop. Check the current method documentation before scheduling synchronization. Main Reports accept `dateFrom` in RFC3339; documentation says the time is interpreted in Moscow time (UTC+3). The CLI passes the provided value unchanged.

Official references:
- [Statistics Main Reports](https://dev.wildberries.ru/en/docs/openapi/reports)
- [Analytics Stocks Report](https://dev.wildberries.ru/en/docs/openapi/analytics)

## Data interpretation boundaries

- Main Reports orders and sales are operational / preliminary data. The sales report is not a final accounting ledger.
- Do not use Main Reports to reconcile final seller settlements. Use itemized sales realization reports in the Finance / Documents category.
- Current Stocks Report data is not a daily history. The documented historical route uses the Seller Analytics CSV report.
- Stock rows expose `quantity`, `inWayToClient`, and `inWayFromClient`. The adapter preserves these fields exactly as returned; it does not silently convert them into a physical `on_hand` value.
- A current stock snapshot and sales rows do not establish a complete movement ledger. The project's stock reconciliation remains `not_verifiable` unless the input includes complete stock-changing movements and comparable opening / closing snapshots.

These boundaries are intentional. The next step is a tested normalization layer that preserves source IDs, time ranges, token scope, report type and original payload before mapping provider fields into business metrics.


## Normalization contract and legacy endpoint migration

The current raw staging sources have a machine-readable mapping specification: [Wildberries normalization contract v1.0.0](WILDBERRIES_NORMALIZATION_V1.md). It is specification-only: it does not activate a mapper. All current provider endpoints remain blocked for automatic canonical writes until source IDs, order state, sale/return direction, currency and stock metric semantics are resolved with fixtures.

WB has announced `POST /api/analytics/v1/order-feed` as a replacement for the legacy Statistics orders and sales methods. Those methods continue to work, but WB says they will be disabled in the future and will announce the date separately. Evaluate Order Feed before investing in a production synchronizer for the legacy endpoints.

Do not map WB-warehouse `quantity` to physical `stock_snapshots.on_hand`: the official documentation defines it as quantity available for customers to add to their cart. Transit fields remain separate metrics.


## Order Feed (preferred replacement for legacy orders and sales)

Wildberries documents `POST /api/analytics/v1/order-feed` as the replacement for the legacy Statistics orders and sales endpoints. It requires an Analytics token. The report covers the last 31 days and selects records by the time of the **current status**, not order creation. Each record is one item in one assembly order.

Fetch a single page:

```bash
wbops wb-order-feed \
  --start "2026-12-17T00:00:00+03:00" \
  --end "2026-12-18T00:00:00+03:00" \
  --limit 500 \
  --output data/order-feed-page-1.json
```

Continue the same page walk by reusing the exact `snapshot_time` returned by the previous page and the returned `next_offset`:

```bash
wbops wb-order-feed \
  --start "2026-12-17T00:00:00+03:00" \
  --end "2026-12-18T00:00:00+03:00" \
  --limit 500 \
  --offset 500 \
  --snapshot-time "2026-12-18T07:00:00Z" \
  --output data/order-feed-page-2.json
```

Do not change `snapshot_time` during one page walk. The first request starts at offset 0 without a snapshot; the API returns the snapshot timestamp. Continue increasing the offset until the API returns an empty `orders` array. The CLI fetches exactly one page per invocation and does not auto-paginate. The page collector is the only layer with bounded 429/5xx retries; it still enforces the method-specific interval of one request per minute for Personal, Service and Base-with-secret tokens, and one request per three hours for Base tokens.

The client validates timezone-aware `start` / `end` values with the same explicit UTC offset, positive unique filter IDs, documented filter-size limits, page size (1–10,000), and the requirement to provide `--snapshot-time` when `--offset` is greater than zero. Available filters can be repeated: `--nm-id`, `--subject-id`, `--brand-name`, and `--tag-id`.

Preserve each page without normalizing it:

```bash
wbops stage-wb --input data/order-feed-page-1.json
wbops staging --source wildberries_analytics_order_feed
wbops schema-drift --source wildberries_analytics_order_feed
```

The raw staging export retains `currency` and `snapshot_time` alongside original order records. A successful response must contain `data.currency`, `data.snapshotTime`, and an `orders` array. Unknown response fields remain in the raw payload; schema-drift diagnostics report field names and JSON types only, never order IDs or values.

The documented lifecycle states are `created`, `buyout`, `cancel`, `return`, and `returnDefective`. `cancelType` further describes cancellations. `sellerPrice` is the seller price after seller discount, excluding WB Club and B2B wholesale discounts; its currency is the top-level `data.currency`. `srid` is the order ID and can link records to other WB reports; `nmId` and `chrtId` are distinct listing and size identifiers. Warehouse type is represented by `isMp`; `warehouseName` / `warehouseRegion` are descriptive, not stable warehouse IDs.

These semantics are documented for future mapping, not permission to write canonical `orders` or `sales`. The current canonical model does not yet preserve the complete status timeline, cancellation type, B2B flag, source currency or report snapshot identity. Order Feed pages therefore remain raw-only and the normalization gate stays blocked.

Full field, status and pagination notes: [Order Feed contract](WILDBERRIES_ORDER_FEED.md). Official docs: [WB Order Feed guide](https://dev.wildberries.ru/en/knowledge-base/articles/01a09d9e-4f79-7016-b641-0718252e6572) and [Analytics API specification](https://dev.wildberries.ru/en/docs/openapi/analytics).
