# Egypt Economic Intelligence Platform

A data engineering platform that collects Egyptian economic data (basic food prices, USD and gold rates, official indicators), cleans it, stores it with history in PostgreSQL, and shows it in a REST API and Grafana dashboards. Everything runs with one `docker compose up`.

Graduation project, DEPI Data Engineering track.

## What it does

- Collects data from 4 sources with 3 techniques (REST APIs, web scraping, an official Excel file).
- Keeps the raw data, then cleans it in staging with quality checks before loading.
- Loads a star schema with SCD Type 2 on products, so price and product history is kept.
- Computes a basket price index and a USD / gold analysis in SQL views.
- Serves the results through FastAPI and two Grafana dashboards.
- Runs on a schedule with Airflow, and logs every run, rejected record and quality check in the `ops` schema.

## Architecture

![Architecture](docs/architecture.png)

Data flow: `sources > connectors > raw > staging > dwh > serving > FastAPI / Grafana`. Airflow runs the pipelines and writes run logs to `ops`. Each source has its own DAG (`fx_gold_daily`, `world_bank_weekly`, `official_file_monthly`, `metro_daily`) with the same 7 tasks: `start_run > extract_and_validate > transform > quality_gate > load > post_load_checks > finish_run`. `start_run` creates a `run_id` for the pipeline; extract-stage rejections are logged against it, and the pipeline passes it to staging functions that explicitly accept it. The Metro staging builder accepts `run_id` and uses it to associate transform-stage rejections with the corresponding run. FastAPI and Grafana read from `serving` only, with the read-only `reader` database user.

| Schema | Purpose |
|---|---|
| `raw` | Source data exactly as received (API JSON, HTML pages, files) |
| `staging` | Cleaned and standardised data, checked by the quality gate |
| `dwh` | Star schema: dimensions (`dim_product` is SCD2) and facts (`fact_price`, `fact_gold_fx`, `fact_indicator`) |
| `serving` | Views only: the contract with the API and Grafana |
| `ops` | `pipeline_runs`, `records_rejected`, `quality_results` |

More detail: [warehouse](docs/warehouse.md), [Airflow and quality](docs/r4_airflow_quality.md), [ingestion](docs/role1_ingestion.md), [sources](docs/sources.md).

## Run locally

Requirements: Docker Desktop and Git.

> **New team member?** Follow the full walkthrough in
> **[docs/TEAM_SETUP.md](docs/TEAM_SETUP.md)** — first-time setup, how to
> populate every source with real data (including the resumable FX/gold
> history backfill), and a read-only validation checklist.

The default setup needs **no private backup**: the normal stack (primary PostgreSQL, FastAPI, HAProxy, Grafana and Airflow) starts without `demo-postgres`, and the API reads from the primary database only.

```powershell
git clone https://github.com/Ali-Ahmed-Farag/DEPI-Data-Engineering-Graduation-Project.git
cd DEPI-Data-Engineering-Graduation-Project
Copy-Item .env.example .env
docker compose up -d --build
docker compose ps
```

No `eco_real_backup.dump` download is required and no backups directory is created: `demo-postgres` is behind the optional `demo-failover` Compose profile, so it is not started in the default configuration. The API health response reports `active_database = primary`.

Wait about 2 minutes, then check `docker compose ps`. All services should be running (`airflow-init` exits with code 0, which is normal).

| Service | URL |
|---|---|
| Airflow | http://localhost:8080 |
| API (docs) | http://localhost:8000/docs |
| Grafana | http://localhost:3000 |
| Postgres | localhost:5432 |

All published ports are bound to `127.0.0.1` (local development only - nothing is reachable from other machines; service-to-service traffic uses the internal Docker network). This is a development configuration, not a production-hardened deployment. Logins come from `.env` (git-ignored; copy `.env.example` and change every value). The database schema is created automatically on first start. Grafana loads the dashboards from `grafana/dashboards/` automatically.

### Optional: Demo Failover mode

An isolated, read-only demo PostgreSQL database can serve reads when the primary PostgreSQL is unavailable. It is **disabled by default**. To enable FastAPI failover to the bundled demo database, use both settings:

1. The Compose profile `demo-failover` - it creates and starts the `demo-postgres` container.
2. `DEMO_DB_HOST=demo-postgres` in `.env` - it makes the FastAPI add the demo database as a fallback target. Without it the API talks to the primary only, even when the demo container is running.

With only the profile enabled, HAProxy can route Grafana to the demo on a primary
TCP failure. FastAPI continues to read from the primary unless `DEMO_DB_HOST` is set.

To enable failover for both FastAPI and Grafana:

1. Obtain `eco_real_backup.dump` through the team's approved private channel ([team Drive folder](https://drive.google.com/drive/folders/1O-u_dPB6MqnOICOzNCt_DY_t5YcwQLYS?usp=drive_link)) and place it at the configured `DEMO_BACKUP_PATH` (default `./backups/eco_real_backup.dump`). The binary is intentionally excluded from Git.
2. Verify the archive - the demo database checks the exact size and SHA-256 before restoring and fails closed on a mismatch:

   ```powershell
   Get-FileHash .\backups\eco_real_backup.dump -Algorithm SHA256
   (Get-Item .\backups\eco_real_backup.dump).Length
   ```

   Expected SHA-256: `0E27E508A6CBE4762E4A36601832CA076768DF9BD2904B50F40E413CBC078F98` - expected size: `1,309,340` bytes.
3. In `.env`, uncomment `DEMO_DB_HOST=demo-postgres`.
4. Start the stack with the profile:

   ```powershell
   docker compose --profile demo-failover up -d --build
   ```

The demo database is a **frozen snapshot** restored once into its own `demo-pgdata` volume - it is not replication - and Airflow stays on the primary. Successful data responses carry an `X-Data-Source` header: `primary` or `demo_fallback`. See [Demo backup and automatic failover](docs/demo_failover.md) for the recovery test, the fallback error classification and operational boundaries.

To return to default mode safely: stop and remove the running containers with `docker compose --profile demo-failover down` (volumes are kept, so the demo snapshot survives), comment `DEMO_DB_HOST` out again in `.env`, then start normally with `docker compose up -d --build`. Omitting the profile only excludes `demo-postgres` from a new `up` - an already-running demo container keeps running until it is stopped or removed.

### Turn on the schedules

Airflow creates every DAG paused. Open http://localhost:8080 and unpause `fx_gold_daily`, `world_bank_weekly`, `official_file_monthly` and `metro_daily` (or run `airflow dags unpause <dag_id>`). `metro_daily` scrapes the 15 shop products at 06:00 Cairo time and then builds staging and loads the warehouse.

To stop: `docker compose down`. To reset all data: `docker compose down -v`.

### Tests

```bash
python -m pip install -r requirements-dev.txt
pytest
```

GitHub Actions runs lint and pytest on every push.

## Data sources

| Source | Technique | Data | Schedule |
|---|---|---|---|
| fawazahmed0 Currency API | REST | USD/EGP rate and gold (24K, 21K, 18K) | Daily |
| World Bank API | REST | Egypt inflation, consumer prices (annual %) | Weekly |
| Metro Markets (static shop site) | requests + BeautifulSoup | Prices of a fixed basket of 15 basic products | Daily (`metro_daily`) |
| Central Bank of Egypt, monthly CPI | pandas (Excel) | Urban consumer price index and year-over-year change | Monthly |

Sources and credits:

- Currency API: [fawazahmed0/exchange-api](https://github.com/fawazahmed0/exchange-api), CC0 licence.
- World Bank open data: indicator FP.CPI.TOTL.ZG for Egypt.
- Central Bank of Egypt, Economic Research time series (index calculated by CAPMAS).
- Metro Markets: product pages scraped politely (2 seconds between requests, clear user agent, stops immediately on HTTP 403, 429 or a detected CAPTCHA - no retries against a block).

Full details of every source are in [docs/sources.md](docs/sources.md).

## Dashboards and API

- **Economic Analytics** (Grafana): basket index, USD/EGP, gold 21K, last-day index change, index over time, USD vs gold vs basket rebased to 100, correlation, and top 7-day price increases and decreases.
- **Pipeline Health** (Grafana): pipeline runs, rejected records and quality check results from the `ops` schema.

API endpoints (see `/docs` for the interactive page):

| Endpoint | Returns |
|---|---|
| `GET /health` | Service and active database status (primary or demo fallback), in the JSON body |
| `GET /prices/latest` | Latest price of every product per source |
| `GET /products/{product_id}/history` | Price history of one product |
| `GET /index` | Basket price index by date |
| `GET /pipeline/status` | Latest status of each pipeline |

Successful responses from the four data endpoints carry an `X-Data-Source` header (`primary` or `demo_fallback`) showing which database served the request.

## Basket index

`Index_t = 100 * SUM(w_i * p_i,t / p_i,0)`, where `w_i` are the basket weights (they sum to 1), `p_i,t` is the average price of product `i` on day `t`, and the base date is the first day on which every basket product has a price. A product with no price on a day takes its last price from the previous 3 days. If a product is still missing after that, the index for that day is empty, so gaps stay visible and nothing is invented. The base date is the first day on which all 15 products have a price after applying the 3-day fill-forward. After the base date, a missing daily price can be filled from the last observed price within 3 days; if it remains missing, that day's `index_value` is `NULL`. In the initial Metro sample, product 1671 (Domty feta cheese) was out of stock, so there was no complete base date and the view returned no rows. By team agreement on 2026-12-04 the long-term out-of-stock 1671 (Domty Feta 500g) was replaced in the fixed basket by product 2895 (Feta Cheese - 1Kg), verified once against the site with the project's own collection policy. Because the index compares the same products over time and had no historical values yet, the series starts on the first day on which all 15 products (with 2895) are priced - that day is the `base_date` and its index value is 100.00. See `docs/warehouse.md` and `docs/sources.md` for the real-data verification and the replacement record.

Existing databases need the [basket migration](docs/warehouse.md#upgrade-an-existing-primary-database)
before running the Metro pipeline with the updated basket.

## Limits of the analysis

- **Short collection period.** Shop prices have been collected for a few days only, so the basket index and the top movers show short-term changes, not trends.
- **Correlation is not causation.** The USD / gold / basket correlation uses daily changes over a short window. It describes how the series moved together, nothing more.
- **Gold is the international spot price** converted to EGP. It is not the jeweller's price in Egypt and leaves out the local premium.
- **Basket of 15 products from one shop.** It is not the official CPI. It does not represent all Egyptian prices.
- **World Bank inflation is annual** and can lag by a year or more. The CBE file lags the CBE web page by a few months, and has gaps in 2007-09 to 2008-06 and 2009-09 to 2010-06.

## Repository layout

```
dags/        Airflow DAGs
src/         connectors, cleaning, transforms, quality checks, ops logging
sql/         schemas, warehouse tables, load scripts, serving views, SQL tests
api/         FastAPI app
grafana/     provisioning and dashboard JSON
docker/      Dockerfiles and database init scripts
docs/        documentation, ERD, sources
tests/       pytest tests and sample data
```

## Team

| Role | Area |
|---|---|
| R1 | Ingestion: APIs, official file, raw store, USD and gold analysis |
| R2 | Scraping, cleaning, staging |
| R3 | Warehouse, SQL, basket index, serving views |
| R4 | Airflow, data quality, ops monitoring |
| R5 | Platform: Docker, API, Grafana, CI, documentation |

