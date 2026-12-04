# Warehouse (PostgreSQL) - R3

Everything lives in one PostgreSQL 16 server with two databases: `eco` (our data) and `airflow` (Airflow metadata). Inside `eco` data moves `raw -> staging -> dwh -> serving`, and `ops` holds monitoring tables. The star schema is drawn in [erd/warehouse_erd.md](erd/warehouse_erd.md).

## Schemas and who can touch what

| Schema | Content | Written by | Read by |
|---|---|---|---|
| `raw` | api_responses, html_pages, files (source data as collected) | connectors via `raw_store.py` | etl_user |
| `staging` | products, prices_clean, fx_gold_clean, indicators_clean | transform step | etl_user |
| `dwh` | dim_date, dim_source, dim_product (SCD2), dim_currency, dim_indicator, fact_price, fact_gold_fx, fact_indicator, basket_weights | load SQL in `sql/load/` | etl_user |
| `ops` | pipeline_runs, records_rejected, quality_results | `ops_log.py` | etl_user |
| `serving` | views only | created by `sql/60_serving.sql` and `sql/65_serving_fx_gold.sql` | **reader** (API and Grafana) |

- `etl_user` owns every schema and writes to raw/staging/dwh/ops. `reader` has SELECT on `serving` only; it cannot see the other schemas. Views run with their owner's rights, so a serving view can read `dwh` / `ops` for `reader`.
- The admin user (`POSTGRES_USER`, see `.env`) is only used to run the `sql/*.sql` files at first start.

## How the database is created

On the FIRST start with an empty `pgdata` volume, `docker/postgres/init/02_run_sql.sh` runs every top-level `sql/*.sql` in name order (00 roles, 10 schemas, 20 raw, 30 staging, 40 dwh, 45 and 46 basket weights, 50 ops, 60 and 65 serving). Role passwords come from `.env` (`ETL_USER_PASSWORD`, `READER_PASSWORD`). Init scripts do NOT run again on an existing volume: use `docker compose down -v` to start clean.

The sub-folders `sql/load/` and `sql/tests/` are not run at start, on purpose.

## Loading the warehouse (for Airflow, task `load`)

One file per source, each file is ONE transaction (dimensions first, then facts):

| File | Source | Reads | Writes |
|---|---|---|---|
| `sql/load/load_prices.sql` | static_site | staging.products, staging.prices_clean | dim_product (SCD2), fact_price |
| `sql/load/load_fx_gold.sql` | fx_gold | staging.fx_gold_clean | dim_currency, fact_gold_fx |
| `sql/load/load_indicators.sql` | world_bank, official_file | staging.indicators_clean | dim_indicator, fact_indicator |

Run them after the quality gate passed. They are safe to run again (idempotent): facts are UPSERTed on their primary key and the SCD2 only closes rows whose attributes changed.

From Python, run the whole file text in one `execute`. Two ways work (both tested):

    sql = open("sql/load/load_prices.sql", encoding="utf-8").read()

    # A) autocommit: the file's own BEGIN/COMMIT control the transaction
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    except Exception:
        conn.cursor().execute("ROLLBACK")   # conn.rollback() does nothing in autocommit mode
        raise

    # B) default mode: psycopg2 opens the transaction (the file's BEGIN only gives a harmless warning)
    try:
        cur.execute(sql)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

If a load fails in the middle, nothing from that file stays in the database.

## Rules the data follows

- Source names must equal `dwh.dim_source`: `fx_gold`, `world_bank`, `static_site`, `official_file`.
- `dim_product.product_id` is the stable id (SKU / URL slug). Every attribute change creates a new row with `is_current = true` and closes the old one (`valid_to`). Only one current row per product.
- `dim_currency` and `dim_indicator` are filled from the real data in staging, nothing is pre-seeded.
- Annual indicators have `period_month = NULL` in staging and `0` in `fact_indicator`. A missing value stays `NULL`; it is never filled.
- If staging holds the same key twice, the latest `observed_at` wins.
- `staging` tables have no UNIQUE / NOT NULL on purpose: the quality gate must find NULLs and duplicates before load.

## Tests and demo data

Run inside the running compose container. The tests only touch rows with test keys and delete them at the end:

    docker compose exec postgres psql -U eco_admin -d eco -f /sql/tests/test_scd2.sql
    docker compose exec postgres psql -U eco_admin -d eco -f /sql/tests/test_load_facts.sql
    docker compose exec postgres psql -U eco_admin -d eco -f /sql/tests/test_basket_index.sql

Each one ends with `PASSED`.

`sql/tests/demo_data.sql` fills staging with 30 days of MOCK data (10 `DEMO-*` products, USD, gold 24/21/18, inflation) and runs the three load files, so the serving views show numbers:

    docker compose exec postgres psql -U eco_admin -d eco -f /sql/tests/demo_data.sql

Use it on dev databases only: it uses the real currency codes, so it would overwrite real data for the same days. Wipe everything with `docker compose down -v`.

## Known limitation

If a product attribute changes and the same day is loaded again, that day can hold one price per product version. Normal runs (one load per day) are not affected.

## Basket index

`serving.v_basket_index` computes `Index_t = 100 * SUM(w_i * p_i,t / p_i,0)` over the products listed in `dwh.basket_weights` (product_id, weight; weights are divided by their total). The base date is the first day on which every basket product has a price; a product without a price takes its last price from the previous 3 days (fill-forward), and a day that is still incomplete shows `index_value = NULL` with `products_missing > 0`.
The real 15-product basket (from docs/sources.md) is seeded by `sql/46_basket_weights_seed.sql` with equal weights, so the index works as soon as the scraper has loaded their prices. With no rows in the table the view returns no rows. `sql/tests/test_basket_index.sql` checks the formula with hand-calculated numbers.

### Performance

On synthetic data (15,000 price rows, 20 basket products, 400 days) the first version of the view took about 2.4 s because the fill-forward used a LATERAL subquery per product and day. It now uses a window function (MAX(...) OVER) and takes about 35 ms with identical output; the existing indexes on date_key and product_key are enough.

## Serving views

`reader` (API and Grafana) can only SELECT from these views. All are plain views, nothing is stored.

| View | File | What it shows |
|---|---|---|
| `serving.v_latest_prices` | 60 | Latest price of every product per source |
| `serving.v_product_history` | 60 | Price history with day-over-day change |
| `serving.v_basket_index` | 60 | The basket index per day (see Basket index) |
| `serving.v_pipeline_status` | 60 | Last run of every source (from `ops.pipeline_runs`) |
| `serving.v_rejected_summary` | 60 | Rejected records grouped by cause (from `ops.records_rejected`) |
| `serving.v_quality_summary` | 60 | Latest result of every quality check (from `ops.quality_results`) |
| `serving.v_fx_gold_daily` | 65 | Daily rate of every currency / gold karat with day-over-day change (EGP per USD, EGP per gram) |
| `serving.v_fx_gold_vs_index` | 65 | Basket index next to USD and 21k gold, each with its daily change |
| `serving.v_fx_gold_index_correlation` | 65 | One-row summary: correlation of DAILY CHANGES (not levels) between USD / gold and the index. Correlation is not causation, and ~30 days is a short window |

File `65` was written by R1 (tasks 6.4 and 6.5) and reviewed and merged by R3.

## Backup for the demo (task 7.8)

### Current validated full-source backup

The current full-source demo fallback is the local file `backups/eco_real_backup.dump` in PostgreSQL custom format (`pg_dump -Fc`). The binary archive is intentionally **not committed to Git** under the `/backups/*.dump` ignore rule (task 8.12).

- Latest full backup verified by R4 on 2026-12-03: SHA-256 `0E27E508A6CBE4762E4A36601832CA076768DF9BD2904B50F40E413CBC078F98`, size `1,309,340` bytes.
- Contents: `raw.api_responses` 15 rows, `raw.html_pages` 105 rows, `raw.files` 3 rows, `dwh.fact_price` 42 rows, `dwh.fact_gold_fx` 42 rows, and `dwh.fact_indicator` 494 rows. This snapshot includes all four sources, including the CBE official-file source.
- The earlier 2026-12-01 archive (SHA-256 `79CCB8132D4EFDAD8BC1B0A721DAC813B76DEF3B601D0162C547225D1E0F0454`, 606,150 bytes) is historical evidence only. It has `raw.files` = 0 and does **not** contain the CBE source; do not use it as the current full-source demo archive.

### Restore and end-to-end validation

- On 2026-12-03, R4 restored the current full-source archive into a separate, disposable `postgres:16` container named `eco_pg_restore_test`. `pg_restore --exit-on-error` exited `0`; the active project database and its volumes were not touched.
- Restored row counts matched the archive. The downstream pipeline/load path was run for `fx_gold`, `static_site`, `world_bank`, and `official_file`: all four runs succeeded, with `26/26` quality checks passed (16 critical pre-load checks and 10 post-load warning checks).
- Warehouse fact counts remained `fact_price=42`, `fact_gold_fx=42`, and `fact_indicator=494` after a simulated source outage. The simulated run was logged as `failed` in `ops.pipeline_runs` and did not alter the restored warehouse data.
- R2 independently verified the restored Metro raw data: 45 HTML pages rebuilt to 15 products / 28 prices; the loader wrote 28 rows on each of two runs, and staging checksums stayed identical across the baseline and both runs (idempotent). Product 1671 remained out of stock with no price row.
- R1's CBE fallback is documented through `OFFICIAL_FILE_PATH`; `tests/test_official_cbe_cpi.py` covers the local-file fallback and clear failure when no local file is configured. The restored full-source archive also contains 3 `raw.files` rows, and the `official_file` restored pipeline passed validation.

### Shared copy and presentation handoff — verified

The team shared the full-source archive in the following folder:

- **Folder:** [Team backup folder](https://drive.google.com/drive/folders/1O-u_dPB6MqnOICOzNCt_DY_t5YcwQLYS?usp=drive_link)
- **File:** `eco_real_backup.dump`
- **Size:** `1,309,340` bytes
- **SHA-256:** `0E27E508A6CBE4762E4A36601832CA076768DF9BD2904B50F40E413CBC078F98`

On 2026-12-03, R2 downloaded the shared copy and independently checked the uploaded local file in the review session. The measured size was exactly `1,309,340` bytes and the locally computed SHA-256 exactly matched the expected value above. The file was identified as a PostgreSQL custom database dump. This confirms that the presentation-side downloaded copy matches the team-reported full-source archive, rather than the older incomplete `79CC...` archive.

R4 also reports a successful restore into a temporary database. The restored `staging.indicators_clean` contained 428 `official_file` (CBE) rows and 66 `world_bank` rows (494 total, matching the live `fact_indicator` count); `official_file_monthly` had 3 successful runs.

The receiver-side size and hash check is complete. The shared archive remains outside Git; only its location and verification evidence are recorded here.

### Shared-folder access control — confirmed

On 2026-12-04, the project owner confirmed that the shared Google Drive folder is configured with **General access = Restricted** and access is limited to current project-team members. The folder is not shared as “Anyone with the link.” No individual email addresses or private permission details are reproduced in this repository. This access-control confirmation is separate from the receiver-side SHA-256 check, which verifies file integrity.

### Reproducibility and safe handling

Create the archive from the running database and copy it out of the container:

```bash
mkdir -p backups
docker compose exec -T postgres pg_dump -U eco_admin -d eco -Fc -f /tmp/eco_real_backup.dump
docker cp "$(docker compose ps -q postgres):/tmp/eco_real_backup.dump" backups/eco_real_backup.dump
```

Restore only into a **separate empty test database/container**. Do not run `docker compose down -v` on the active project stack as a restore shortcut: it deletes the active PostgreSQL, Grafana, and Airflow volumes. The verified procedure uses a disposable `postgres:16` container; remove that test container after validation. Never replace or wipe the live project database to rehearse the demo.

### Team progress record

- **R1:** CBE manual-file fallback via `OFFICIAL_FILE_PATH` documented and covered by the local-fallback test.
- **R2:** restored raw-to-staging rebuild and idempotent loader verified.
- **R3:** backup/restore procedure documented; dump files excluded from Git and destructive restore behavior explicitly guarded.
- **R4:** full-source archive restored; all four source load paths and quality checks verified; simulated outage preserved the warehouse snapshot.
- **R5 / platform handling:** the archive remains outside the repository, and restore verification was performed in an isolated disposable database/container.

The technical backup, restore, and team handoff requirements for **Task 7.8 are complete**: the full-source archive is documented, available in the shared team folder, and independently verified by the presentation-side recipient using the expected size and SHA-256. The binary archive remains outside Git. **Task 7.9's engineering review was completed separately and PR #66 was approved by R4 and merged**; Metro Markets' written approval and its date, approved scope, and internal correspondence reference are confirmed complete and verified by the team. Private correspondence is not published in the repository.

## Verified on real data

### Prices and basket index (R2 Metro sample, 2026-11-26)

Checked in Docker from an empty database with R2's sample in `samples/r2_to_r3/` (15 products, 14 prices):

- The two CSV files load into `staging.products` and `staging.prices_clean` without any change (15 and 14 rows).
- `sql/load/load_prices.sql` gives 15 current products and 14 rows in `fact_price`, with 0 NULL prices. `serving.v_latest_prices` shows 14 rows.
- Running the load a second time creates no new SCD2 rows and `fact_price` stays at 14 rows (idempotent).
- Product 1671 was out of stock, so it has no price row, and the test database holds no earlier price for it. The fill-forward (last price from the previous 3 days) has nothing to carry for 1671, so there is no `base_date` and `serving.v_basket_index` returns no rows. It starts returning rows on the first day on which all 15 products have a price.
- With a temporary price for 1671 (rolled back afterwards) the view returns `index_value = 100.00`, `products_count = 15`, `products_missing = 0`, `base_date = 2026-11-26`.

### Pipeline run on real data (metro_daily, 2026-11-30)

Checked in Docker from an empty database with the `metro_daily` DAG (real scrape of metro-markets.com, two successful runs on the same day):

- 15 current products and 14 rows in `fact_price` for one day. The second run changed nothing (UPSERT).
- `serving.v_pipeline_status`: latest run `success`, 15 records.
- `serving.v_quality_summary`: all checks passed. The run executes 7 checks: 4 critical ones before the load (`row_count` above 0 in staging, `nulls`, `duplicates`, `price_range`) and 3 warnings after it (`row_count` drop in `fact_price`, `freshness`, `price_jump`). `row_count` exists in both phases and the view keeps only the latest result per check name (`DISTINCT ON`), so it shows 6 rows, with `row_count` as its post_load result.
- `serving.v_rejected_summary`: empty, no record was rejected in this run.
- `serving.v_basket_index`: still empty, because product 1671 again has no price (14 prices out of 15). The index starts on the first day on which all 15 products have a price.
- Across all three `metro_daily` runs so far (two scheduled, one manual), `raw.html_pages` holds 45 rows (source=`static_site`), `staging.products` holds 15 rows, `staging.prices_clean` holds 28 rows. The `transform` task of the manual run (`manual__2026-11-30T18:58:17+00:00`) finished `success` (18:58:54 -> 18:58:56), and every task of that run (`start_run`, `extract_and_validate`, `quality_gate`, `transform`, `load`, `post_load_checks`, `finish_run`) was `success`.

### Basket replacement (2026-12-04, team agreement)

Product **1671** (Domty Feta Cheese Tetra Pack, 500 g) was long-term out of
stock (its page answered HTTP 200 with a listed price but
`product:availability = "out of stock"`, so staging kept the product row and
never wrote a price row). That left the basket with 14 of 15 prices on every
observed day, so `serving.v_basket_index` had no complete basket day and
returned no rows (see the historical notes above — they are preserved as
evidence of the pre-replacement state).

By team agreement on **2026-12-04** the basket slot "white cheese" was
replaced: product **2895** (Feta Cheese - 1Kg, category "Egyptian Soft
Cheese", listed at 119.99 EGP with a 134.99 EGP old price) is now in the
fixed basket. The replacement page was verified once on 2026-12-04 with the
project's own polite collection settings (one HTTP request,
`EcoPlatformBot/1.0 (student project)`, no retries or evasions): HTTP 200,
ID 2895, `og:title`/breadcrumbs present, meta price 119.99 EGP matching the
visible price, `availability = "in stock"`, and the 1Kg size parsed into
`unit_price` per kg. The owner confirmed the written Metro permission covers
the added URL (details retained internally, not published).

Implications for the index:

- `dwh.basket_weights` keeps exactly 15 rows: 1671 was replaced in place by
  2895 (equal weights kept, 1/15 each).
- The index has **no historical values to rebase**: it was empty, so the
  series simply starts on the first day on which all 15 products (now with
  2895) have prices. That first day becomes the `base_date` and its
  `index_value` is 100.00 by construction. The index must not reuse 1671's
  (nonexistent) price history — and it does not.
- Nothing was deleted: 1671's raw pages, staging product row and
  `dim_product` SCD2 entry stay as history; it simply no longer receives new
  observations.

#### Upgrade an existing primary database

After updating the checkout, run the migration against the existing primary
before the first Metro run with the new basket:

```sh
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /sql/migrations/2026-12-04_replace_white_cheese.sql'
```

The migration transfers the old slot weight to 2895 in a transaction. It also
repairs a basket containing both IDs after a seed rerun. It checks that the
result has 15 products and leaves an already migrated basket intact. Fresh
databases get the replacement from the seed. Wait for the next successful
Metro load to bring in prices for 2895.

### Still to verify

The index over several days of real prices, and `v_rejected_summary` with real rejected records (`tests/integration/run_rejected_check.py` covers this: it runs on the database of the running stack, inserts a temporary bad page into `raw.html_pages` and deletes it afterwards, but it leaves an `integration_test` run in `ops.pipeline_runs` and the rejected row in `ops.records_rejected`, so use it on a dev database only).
