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

If a source is down during the demo, the database can be restored from a backup of a real run.

- File: `eco_real_backup.dump` (pg_dump custom format, about 590 KB). It is NOT in the repository (8.12: no raw data on GitHub); R3 keeps it. SHA-256: `79CCB8132D4EFDAD8BC1B0A721DAC813B76DEF3B601D0162C547225D1E0F0454`.
- Content (taken on 2026-12-01 after real runs of `metro_daily`, `fx_gold_daily` and `world_bank_weekly`): `raw.html_pages` 45 rows, `raw.api_responses` 4, `dwh.fact_price` 28, `dwh.fact_gold_fx` 7, `dwh.fact_indicator` 66.
- The official file (CBE) is not in it: the CBE site answered the download with `403 Forbidden` from the Codespace, so `official_file_monthly` failed at `extract_and_validate`.

Create it (bash; `.gitignore` excludes `/backups/*.dump`, so the dump cannot be committed by mistake):

    mkdir -p backups
    docker compose exec -T postgres pg_dump -U eco_admin -d eco -Fc > backups/eco_real_backup.dump

WARNING: the restore below starts with `docker compose down -v`, which DELETES all volumes of the current Compose project (PostgreSQL data, Grafana data, Airflow logs). Run it only on a new test stack that can be wiped, never on a stack that holds data you need.

Restore on a fresh stack (bash; Windows PowerShell 5.1 does not support `<`, use Git Bash, WSL or the Codespace):

    docker compose down -v
    docker compose up -d --build
    docker compose exec -T postgres pg_restore -U eco_admin -d eco --clean --if-exists < backups/eco_real_backup.dump

Tested on 2026-12-02 in a Codespace on an empty stack: exit code 0, the same row counts as above, `reader` sees `serving.v_latest_prices` (14 rows) and is denied on `dwh`, and `GET /prices/latest` returns the prices.

### Local isolated restore + R2 staging validation (2026-12-03)

Separately from the Codespace test above, the same dump was verified locally on an isolated PostgreSQL **16.15** container (own volume, host port 25432, fresh empty `eco`; the archive carries no `CREATE ROLE`, so `etl_user` / `reader` were created `NOLOGIN` in the test instance only). The dump SHA-256 was re-verified before use: `79CCB8132D4EFDAD8BC1B0A721DAC813B76DEF3B601D0162C547225D1E0F0454` (606,150 bytes).

- `pg_restore --exit-on-error -U eco_admin -d eco /tmp/eco_real_backup.dump` exited **0** with no errors (no `--clean` needed: the test database was empty).
- Restored row counts, exact match: `raw.html_pages` 45, `raw.api_responses` 4, `raw.files` 0, `staging.products` 15, `staging.prices_clean` 28, `dwh.fact_price` 28, `dwh.fact_gold_fx` 7, `dwh.fact_indicator` 66. All five schemas and all 9 `serving` views were restored. Restored tables are owned by `etl_user`, and the `reader` ACLs on `serving` were preserved.
- Read-only dry run of the pure rebuild (`build_static_site_staging()`): 45 pages in -> 15 products / 28 prices / 0 rejected (3 skipped: product 1671 out of stock). Products and prices checksums matched the restored staging exactly after schema-scale normalization (`unit_price NUMERIC(12,4)` rounds on insert, so the raw-float value is stored already rounded).
- Actual loader, twice: `load_static_site_staging(run_id=...)` on runs 10 and 11 in `ops.pipeline_runs` (dag_id `r2_restore_validation`): both wrote **28 rows**, both `success`, no error message; `ops.records_rejected` stayed empty for both runs.
- Idempotency: baseline == run 1 == run 2 by SHA-256 checksums for both `staging.products` and `staging.prices_clean`.
- Product 1671 is in `staging.products` (1 row) and has no price row (out of stock). `raw.html_pages` (45) and `dwh.fact_price` (28) were not changed by the loader, and no other source's staging rows were touched.
- The production database was never touched: everything ran against the isolated instance only.

This proves the R2 part of task 7.8 (the backup restores cleanly and the scraper/staging path works from the restored data). The other roles' fallbacks and the checklist tick remain open.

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

### Still to verify

The index over several days of real prices, and `v_rejected_summary` with real rejected records (`tests/integration/run_rejected_check.py` covers this: it runs on the database of the running stack, inserts a temporary bad page into `raw.html_pages` and deletes it afterwards, but it leaves an `integration_test` run in `ops.pipeline_runs` and the rejected row in `ops.records_rejected`, so use it on a dev database only).
