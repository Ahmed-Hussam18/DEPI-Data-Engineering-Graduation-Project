# R2 -> R3 staging sample handoff (Metro Markets / static_site)

Real staging data exported directly from `staging.products` and
`staging.prices_clean` (PostgreSQL) on the `feature/r2-static-scraper`
branch. Column names and order match `sql/30_staging.sql` and are exactly
what `sql/load/load_prices.sql` reads.

## Files

### metro_products_sample.csv (15 records = the fixed basket)

| column | type (staging) | meaning |
|---|---|---|
| product_id | TEXT | the stable site id (`product:retailer_item_id`, never from the name) |
| name | TEXT | normalized product name |
| category | TEXT | deepest breadcrumb category of the product page |
| unit | TEXT | kg / g / l / ml / pc, parsed from the name (task 3.5) |

### metro_prices_clean_sample.csv (14 records; product 1671 is out of stock)

| column | type (staging) | meaning |
|---|---|---|
| product_id | TEXT | same stable id as products |
| source | TEXT | always `static_site` (= `dwh.dim_source`) |
| price | NUMERIC(12,2) | current shelf price, EGP |
| unit_price | NUMERIC(12,4) | price per BASE unit (kg / l); NULL for `pc` products (eggs 9478) — the column itself is nullable by design |
| currency | TEXT | EGP |
| price_date | DATE | Africa/Cairo calendar day of the observation |
| observed_at | TIMESTAMPTZ | observation instant, `YYYY-MM-DD HH:MM:SS+02` (Africa/Cairo offset) |
| old_price | NUMERIC(12,2) | struck-through price before a discount; empty = no discount that day (only 6565 had one) |

## Conventions

- UTF-8, comma separated, header row included, `""`-quoting only when needed.
- SQL NULL -> empty field. Decimals keep the stored column scale
  (`59.9900`, `648.8667`).
- `observed_at` keeps its timezone offset (`2026-11-26 03:41:34+02:00`).

## Collection facts

- Source: `static_site` / https://www.metro-markets.com (server-rendered
  product pages, user agent `EcoPlatformBot/1.0 (student project)`).
- Collection date: **2026-11-26** (Cairo). All 14 prices share
  `price_date = 2026-11-26`.
- Timestamp limitation (documented): all rows carry the run-level timestamp
  `2026-11-26 03:41:34+02:00` — the exact per-page collection instants were
  not preserved by the one-off collection script (its metadata saved only
  statuses and duration). The collection window was ~03:40:50-03:41:34
  Cairo; treat per-page ordering within the run as unknown.
- Product **1671** (Domty Feta Cheese Tetra Pack) was **out of stock** on
  the collection day: it appears in products but has **no price row** — by
  design, `staging.prices_clean` must not hold NULL prices.
- No raw HTML is included here; the raw pages live in `raw.html_pages`
  (15 rows) and are re-parseable via `load_static_site_staging()`.
