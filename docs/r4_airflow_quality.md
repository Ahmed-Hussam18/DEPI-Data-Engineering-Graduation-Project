# Role 4: Airflow Orchestration & Data Quality (documentation)

## What it does
Airflow coordinates extraction, raw persistence, staging transformation, data-quality checks, warehouse loading, and monitoring in `ops.*`.

| Component | File | Responsibility |
|---|---|---|
| DAG template | `src/common/pipeline.py` | `make_source_dag()` builds the standard 7-task pipeline for each source |
| Monitoring logger | `src/common/ops_log.py` | Only writer to `ops.pipeline_runs`, `ops.records_rejected`, `ops.quality_results` |
| Quality checks | `src/quality/checks.py` | Pre-load critical checks (`quality_gate`) and post-load warning checks (`post_load_checks`) |

## Standard DAG Task Flow

    start_run -> extract_and_validate -> transform -> quality_gate -> load -> post_load_checks -> finish_run

- **Retries & failure tracking:** default `retries=3` and `retry_delay=5 minutes` (fx_gold, world_bank, metro); `official_file_monthly` is conservative at `retries=2` (task 7.9). `catchup=False`, `max_active_runs=1` (one run per source at a time).
- **Blocked vs transient errors (task 7.9):** HTTP 403/429 and CAPTCHA/anti-bot challenges raise `SourceBlockedError` / `ChallengeDetectedError` (`src/connectors/base.py`), which `extract_and_validate` converts to `AirflowFailException` - the task fails **immediately with no retries** (a blocked request is never retried to overcome the block). Ordinary transient network errors keep the plain retry policy above.
- **Final failure callback:** `_on_failure` updates `ops.pipeline_runs` with `status='failed'` and `error_message` when the task fails for good - immediately for blocked/challenge errors (`AirflowFailException`), or after retries are exhausted for ordinary errors.
- **Metro scraping task hard stop:** `dags/metro_daily.py` sets `extract_timeout=timedelta(minutes=15)` on `extract_and_validate` (a real run takes about one minute).
- **Staging `run_id` propagation:** `_call_staging()` inspects the staging function signature and passes `run_id=run_id` when supported (used by `load_static_site_staging(run_id=None)` to link transform rejections in `ops.records_rejected`), while keeping zero-argument staging functions compatible.
- **Warehouse loading:** `load` executes the source SQL script under `sql/load/` (`load_fx_gold.sql`, `load_indicators.sql`, `load_prices.sql`).
- **Timezone:** `Africa/Cairo` (`AIRFLOW__CORE__DEFAULT_TIMEZONE: Africa/Cairo` in `docker-compose.yml` and `pendulum` start dates).

## Scheduled DAGs
| DAG ID | File | Source | Schedule (Africa/Cairo) |
|---|---|---|---|
| `fx_gold_daily` | `dags/fx_gold_daily.py` | `fx_gold` | `0 6 * * *` (daily at 06:00) |
| `metro_daily` | `dags/metro_daily.py` | `static_site` | `0 6 * * *` (daily at 06:00) |
| `world_bank_weekly` | `dags/world_bank_weekly.py` | `world_bank` | `0 6 * * 0` (weekly, Sunday at 06:00) |
| `official_file_monthly` | `dags/official_file_monthly.py` | `official_file` | `0 6 1 * *` (monthly, 1st at 06:00) |
| `hello_dag` | `dags/hello_dag.py` | `test` | Sample DAG for setup verification |

> Note: Airflow is configured with `AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION: "true"`. Unpause active DAGs in the UI (`http://localhost:8080`) or via `airflow dags unpause <dag_id>`.

## Quality Checks (`src/quality/checks.py`)
All results are logged to `ops.quality_results` via `ops_log.log_quality()`.

### Critical Checks (`phase='pre_load'`, `severity='critical'`)
Executed in `quality_gate` before `load`. Any failed check raises `AirflowFailException` and stops warehouse loading:
- `row_count`: ensures `staging.*` has at least 1 row for the source.
- `nulls`: checks required key/value columns (`world_bank` allows `value IS NULL` and `period_month IS NULL` per task 4.10).
- `duplicates`: checks uniqueness on the natural key in staging.
- `price_range`: ensures `price > 0` (`prices_clean`), `rate > 0` (`fx_gold_clean`), and `CPI_URBAN_INDEX > 0` (`indicators_clean`, with non-CPI values allowed unless `< -100`).

### Warning Checks (`phase='post_load'`, `severity='warning'`)
Executed in `post_load_checks` after `load`. Failures are logged to `ops.quality_results` and Airflow logs without failing the DAG:
- `row_count`: warns if loaded rows in the last 24h dropped by > 30% compared to the previous successful run.
- `freshness`: warns if the latest observed date in `dwh` exceeds the source threshold (`static_site`: 2 days, `fx_gold`: 3 days, `official_file`: 365 days, `world_bank`: 730 days).
- `price_jump`: warns if any daily series in `dwh.fact_price` or `dwh.fact_gold_fx` changed by > 50% day-over-day.

## Verification & Tests
- Unit tests: `tests/test_r4_quality.py` (pre-load checks, post-load warnings, and `ops_log` helpers).
- Airflow CLI check: `docker exec eco_airflow_scheduler airflow dags list-import-errors`
