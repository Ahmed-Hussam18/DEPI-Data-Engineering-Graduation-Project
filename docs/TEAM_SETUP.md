# Team Setup & Real-Data Bootstrap

This guide takes a new team member from an empty clone to a locally running
platform with real collected data. It complements the README quick start and
goes deeper into first-time setup, data acquisition per source, and validation.

Everything here targets the **default local mode** (no private dump needed).
The optional Demo Failover mode is documented separately in
[demo_failover.md](demo_failover.md) and is not required for onboarding.

---

## A. First-time installation

**Requirements:** Git and Docker Desktop (Windows). Nothing else - Python
dependencies live inside the containers.

```powershell
git clone https://github.com/Ali-Ahmed-Farag/DEPI-Data-Engineering-Graduation-Project.git
cd DEPI-Data-Engineering-Graduation-Project
Copy-Item .env.example .env
docker compose up -d --build
docker compose ps
```

- Open `.env` and set **your own** local passwords before the first start
  (`POSTGRES_PASSWORD`, `ETL_USER_PASSWORD`, `READER_PASSWORD`, Grafana and
  Airflow passwords). Never commit `.env`.
- The first start initializes the PostgreSQL schemas automatically (raw /
  staging / dwh / serving / ops) into the fresh local volume. This happens
  once; later starts reuse the volume.
- **All Airflow DAGs are created paused** (`AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION=true`).
  Nothing collects data until you unpause a DAG (see below).
- If the Compose file changes (new mounts etc.), a plain `docker compose up -d`
  recreates the affected containers. Data volumes are kept.
- **Never run `docker compose down -v`** as a routine setup or troubleshooting
  step: it deletes the local PostgreSQL, Airflow and Grafana volumes and all
  collected data with them.

Wait about 2 minutes, then confirm the services:

```powershell
docker compose ps
```

All services should be `Up`/`healthy` (`airflow-init` exits 0 on first start).
Note: adding the `./scripts` bind mount (see FX backfill below) requires one
`docker compose up -d` after pulling a version of the repository that contains
it, so the scheduler container is recreated with the mount.

---

## B. Real data acquisition (all four sources)

Every DAG is paused on creation. For each source: **unpause first, then
trigger one manual run** (a manually triggered run of a paused DAG stays
`queued` and never executes). In the Airflow UI at <http://localhost:8080>:
unpause the toggle, then use the trigger button. From PowerShell:

```powershell
docker compose exec airflow-scheduler airflow dags unpause <dag_id>
docker compose exec airflow-scheduler airflow dags trigger <dag_id>
```

### 1. FX and Gold - fawazahmed0 Currency API (daily)

The `fx_gold_daily` DAG collects **today's rates** (USD, EUR, GBP, SAR and
gold 24K/21K/18K derived from XAU). To fill history, the repository ships a
resumable backfill script that is mounted read-only into the scheduler at
`/opt/airflow/scripts`:

```powershell
$endDate = Get-Date -Format "yyyy-MM-dd"
docker compose exec airflow-scheduler python /opt/airflow/scripts/backfill_fx_gold.py 2024-03-02 $endDate
```

How it behaves:

- It requests one API payload per calendar day from `2024-03-02` (the API's
  earliest supported day) to the current date, stores every response in
  `raw.api_responses` first, and sleeps 0.5s between days.
- A date is skipped when a stored payload for it already validates completely,
  so the script can be interrupted and re-run safely.
- Days the source does not have (404 on both endpoints) are reported as
  **unavailable** - they are never invented or interpolated.
- Days after the API's latest published date answer 404 and are reported
  until the source publishes them; future daily runs pick them up.

**After the backfill finishes**, trigger `fx_gold_daily` once: its normal
pipeline rebuilds `staging.fx_gold_clean` from all stored raw payloads and the
idempotent loader writes the history into `dwh.fact_gold_fx`. Then enable the
daily schedule (keep the DAG unpaused) so new days accumulate automatically.

### 2. World Bank - annual inflation (weekly)

The `world_bank_weekly` DAG calls the World Bank API once; **every response
already contains the full annual series** for Egypt (indicator
`FP.CPI.TOTL.ZG`, annual %, currently 1960-2025), so one manual run ingests
the complete history. These are **annual values, not monthly values**.

Trigger `world_bank_weekly` once for initial ingestion, then enable its weekly
schedule.

### 3. Metro Markets - fixed basket of 15 products (daily)

`metro_daily` scrapes **only the approved fixed basket of 15 product pages**
(2s between requests, honest bot user agent, immediate stop on HTTP 403/429
or a CAPTCHA challenge - no retries against a block, no scope expansion, no
bypass mechanisms). Trigger `metro_daily` once for the first real collection,
then enable its daily schedule.

Notes:

- The **basket index starts only after all 15 products have valid prices** on
  one day (`base_date`); that day's index value is 100.00 by construction.
- The project **does not backfill unavailable historical Metro prices**. The
  local history grows from successful future daily runs.
- A product that is out of stock keeps its product row but gets no price row
  that day; the gap stays visible.

### 4. CBE CPI - manual official workbook (monthly, paused by policy)

Automated CBE downloading must stay disabled
(`OFFICIAL_FILE_AUTO_DOWNLOAD=false`). The operator downloads the official
all-years workbook manually from:

<https://www.cbe.org.eg/en/economic-research/time-series/downloadlist?category=706A9057F8454F7284BE8143070D88C4>

(CPI -> Monthly -> All Years; the documented direct link is
`https://www.cbe.org.eg/-/media/project/cbe/listing/time-series/inflation/cpi/cpi--monthly_.xls`)

and places it at:

```text
data/raw_files/cpi--monthly_.xls
```

Then unpause and trigger `official_file_monthly` once. The connector registers
the file in `raw.files`, the staging builder writes two monthly series
(`CPI_URBAN_INDEX` as published, and `CPI_URBAN_YOY` computed only where the
previous year's month exists), and the loader upserts them into
`dwh.fact_indicator`. Replace the file manually whenever a newer official
workbook is obtained, then trigger the DAG again.

- Keep `OFFICIAL_FILE_AUTO_DOWNLOAD=false`; automated CBE access has not been
  approved.
- **Never commit or upload the real `.xls` workbook** - `data/raw_files/*` is
  git-ignored except `.gitkeep`.
- Do not confuse the small parser test sample in `tests/samples/`
  (`cbe_cpi_monthly_2025_2026.xlsx`, one fiscal year) with the full all-years
  production workbook. Only the official all-years workbook goes into
  `data/raw_files/`.

---

## C. How to see the data

| Service | URL |
|---|---|
| Airflow | <http://localhost:8080> |
| FastAPI (Swagger) | <http://localhost:8000/docs> |
| Grafana | <http://localhost:3000> |

- **Economic Analytics** (Grafana) displays the basket index, USD/EGP, gold
  and their analytics.
- **Pipeline Health** (Grafana) displays pipeline run status, rejected records
  and quality-check results.
- **Historical FX/gold charts need an appropriate Grafana time range**: the
  dashboard defaults to *Last 30 days*. To see the backfilled history open the
  time picker and select a custom range (e.g. from 2024-03-02). The data is
  there; the UI filter is what hides it.
- **CBE CPI has no Grafana panel and no FastAPI endpoint today.** The loaded
  CPI data is visible only through SQL (see the validation checklist below).
  A dedicated inflation panel/endpoint would be a future task.

---

## D. Local data versus shared data

- Each member's Docker setup has **its own PostgreSQL database and its own
  Docker volumes**. Cloning the repository does **not** copy another member's
  database.
- Every member can ingest data independently with the steps above; two local
  installations never see each other's data.
- A database **visible to everyone requires a central deployment**; local
  Docker installations are independent by design.
- A database dump is a **frozen snapshot, not live synchronization**.
- The currently documented shared backup is dated **2026-12-03**. It predates
  the 2026-12-04 FX/gold historical backfill and the basket replacement
  (product 2895), so a restored copy starts from the older state and needs the
  bootstrap steps above to catch up.
- Database dumps stay **outside Git** and are distributed only through the
  team's approved restricted Drive folder (access-restricted, size and
  SHA-256 verified).

---

## E. Validation checklist (read-only)

Run psql from the repo root (`POSTGRES_USER` defaults to `eco_admin`):

```powershell
docker compose exec postgres psql -U eco_admin -d eco
```

Or one-off: `docker compose exec postgres psql -U eco_admin -d eco -c "<query>"`.

### Latest Metro prices

```sql
SELECT product_id, product_name, price_date, price
FROM serving.v_latest_prices ORDER BY product_id;
```

Success: one row per collected product (up to 15), with recent dates.

### Basket index

```sql
SELECT * FROM serving.v_basket_index ORDER BY index_date;
```

Success: rows starting at the first day all 15 products had prices
(`base_date`), first `index_value` = 100.00. **Empty result = no complete
basket day yet** (a product is/was out of stock) - a normal state for a fresh
install, not an error.

### FX / gold history

```sql
SELECT MIN(rate_date) AS first_day, MAX(rate_date) AS last_day,
       COUNT(DISTINCT rate_date) AS days, COUNT(*) AS rows
FROM serving.v_fx_gold_daily;
```

Success: `first_day` back to 2024-03-02 (after the backfill), 7 rows per day.
An empty result or a single recent day means the backfill has not been run yet
on this machine - **a not-yet-loaded source, not a failed pipeline**.

### World Bank and CBE indicators

```sql
SELECT s.source_name, i.indicator_code, i.frequency,
       COUNT(*) AS rows, MIN(f.period_year) AS first_year, MAX(f.period_year) AS last_year
FROM dwh.fact_indicator f
JOIN dwh.dim_source s     ON s.source_key = f.source_key
JOIN dwh.dim_indicator i  ON i.indicator_key = f.indicator_key
GROUP BY 1, 2, 3 ORDER BY 1, 2;
```

Success: `world_bank / FP.CPI.TOTL.ZG / annual` with a wide year range, and
`official_file / CPI_URBAN_INDEX` plus `CPI_URBAN_YOY` / monthly (after the
manual CBE ingestion). Missing `official_file` rows = the CBE step was not
done yet on this machine.

### Pipeline runs (what ran and how)

```sql
SELECT source, dag_id, run_date, status, started_at, records_count, error_message
FROM serving.v_pipeline_status ORDER BY source;
```

Success: `status = success` per source. **Distinguish a source that has never
run (no row for it) from a failed run (`status = failed`, with an
`error_message`)** - and a paused DAG shows no new rows at all.

### Rejected records and quality results

```sql
SELECT source, stage, reason, rejected_count FROM serving.v_rejected_summary
ORDER BY rejected_count DESC;

SELECT source, check_name, severity, phase, passed
FROM serving.v_quality_summary ORDER BY source, check_name;
```

Success: quality checks `passed = true`; an empty rejected summary means no
record was rejected (normal for clean runs).

### API spot checks

- <http://localhost:8000/health> - `active_database: primary`.
- <http://localhost:8000/prices/latest> - latest Metro prices.
- <http://localhost:8000/index> - basket index rows (empty until a complete
  basket day exists).

---

## Quick reference: bootstrap order

| Step | Action | DAG |
|---|---|---|
| 1 | Start the stack, unpause + trigger once | `world_bank_weekly` (full history in one run) |
| 2 | Unpause + trigger once | `metro_daily` (starts the daily local history) |
| 3 | Backfill script, then unpause + trigger once | `fx_gold_daily` (2024-03-02 -> today) |
| 4 | Manual workbook, then unpause + trigger once | `official_file_monthly` (CPI history) |
| 5 | Leave all four unpaused so the schedules keep the data current | - |
