# Task 7.9 — Responsible Scraping: R2 Consolidation Report

Prepared by R2 (Ali Ahmed Farag) on 2026-12-03/04, branch
`fix/r2-scraping-hardening` @ `444b607` (PR #66). This is the R2
consolidation required by Issue #64, recorded as a project documentation
artifact. **Honest note:** this report has not been posted as an Issue
comment yet (GitHub comments were outside the allowed workflow when it was
prepared); posting it on Issue #64 remains an open action.

**Result: Pass (implementation) — team-lead operational decisions selected; written source permissions remain external follow-ups.**

## What R2 checked

1. `robots.txt` for both Metro domains — fetched and dated.
2. Metro Terms & Conditions — fetched and dated; cross-checked with R1's
   independent full review (Issue #64).
3. Scraper User-Agent, 2-second delay, 15-page basket, schedule, timezone.
4. HTTP 403/429/CAPTCHA handling vs the documented policy — code and tests.
5. Retry behavior: transient vs blocked/challenge.
6. DAG concurrency (`max_active_runs`), extraction timeout, `catchup`.
7. Published samples and raw-data retention (cross-check with R3's review).
8. `docker-compose.yml` port exposure and `.env` handling.

## Evidence

| Item | Evidence |
|---|---|
| robots.txt open (2026-10-22 + 2026-12-03, HTTP 200) | `docs/sources.md` §Responsible Scraping; fetched directly |
| T&C silent (2026-10-22 + 2026-12-03) + R1's review | `docs/sources.md`; Issue #64 comment by @Ahmedsayed-oss (2026-12-03) |
| User-Agent / delay / 15 pages / schedule / timezone | `src/connectors/static_site.py` (HEADERS, `DELAY_SECONDS = 2`, `BASKET` 15 entries); `dags/metro_daily.py` |
| 403/429/CAPTCHA → immediate stop, **no retries** | `src/connectors/base.py` (`SourceBlockedError`, `ChallengeDetectedError`); `src/common/pipeline.py` (`extract_and_validate` → `AirflowFailException`); PR #60 |
| Transient errors stay retriable | `tests/test_official_file.py::test_transient_error_keeps_runtime_error`; `tests/test_captcha_retry.py::test_plain_error_is_not_converted_keeps_retry_policy` |
| `max_active_runs=1` (all source DAGs) + Metro `execution_timeout=15min` | `src/common/pipeline.py`; `dags/metro_daily.py`; verified in Airflow 2.11 (isolated container, `--network none`) |
| CBE manual-only by default; automated download disabled unless explicitly opted in | `src/connectors/official_file.py`; `OFFICIAL_FILE_AUTO_DOWNLOAD=false` in Compose / `.env.example` |
| CBE successful download regression | `tests/test_official_file.py::test_download_returns_exact_response_bytes_on_http_200`, `test_fetch_writes_downloaded_bytes_to_save_dir` |
| Challenge detection zero false positives | 45 real collected pages scanned; no marker present (the word "cloudflare" alone never triggers) |
| Ports bound to 127.0.0.1 / `.env` untracked | `docker-compose.yml` (resolved config `host_ip: 127.0.0.1` ×4); `.gitignore`; `git ls-files .env` empty |
| CI | PR #66 runs #209/#211/#212: success on head `444b607` |

## Findings / follow-up

1. **Metro raw snapshot atomicity (additional hardening):** `StaticSiteConnector.run()` now validates the complete 15-product HTTP-200 basket before writing anything to `raw.html_pages`. `raw_store.store_html_pages()` writes the entire batch in one database transaction. A partial network failure, non-200 response, invalid row, or database insert failure cannot leave a partial batch in raw storage for a later staging rebuild. Regression tests cover partial fetches, non-200/invalid pages, and transaction rollback.
2. **Validation observability:** rejected Metro rows are written to `ops.records_rejected` before an incomplete snapshot raises `IncompleteExtractionError`, so failed attempts retain diagnostic evidence.
3. **CI hardening:** the Airflow test job installs pytest without `--user` inside the Airflow virtualenv and uses a writable temporary `AIRFLOW_HOME` / log directory. Airflow tests validate actual production DAG settings and parse source DAG files without requiring a metadata database.



1. **Metro operational decision:** retain the bounded 15-product scraper with one retry for transient failures; every product must validate before transform/load; 403/429/CAPTCHA remain immediate no-retry stops. Written permission has not been obtained and remains an external follow-up before expanding the scraper's scope.
2. **CBE operational decision:** manual-only by default through `OFFICIAL_FILE_PATH`. Automated HTTP download is disabled unless `OFFICIAL_FILE_AUTO_DOWNLOAD=true` is deliberately configured after an approved access decision. Written permission has not been obtained.
3. **Open historical question (not invented):** R4's database showed 120 `raw.html_pages` rows (8 fetches per URL) against 7 joined `metro_daily` runs. A separate SELECT-only check found one historical orphan 15-page batch without a matching pipeline run, but does not explain R4's exact timestamps.
4. **Unused reference artifact:** `tests/samples/metro_category_excerpt.html` is not used by tests or production code; it remains pending a separate cleanup decision.
5. **Review gate:** the previous R4 LGTM review is marked `DISMISSED`; a fresh active approval is still required for the latest PR head.

## Status of Task 7.9

The follow-up changes require a complete 15/15 Metro snapshot before transform/load and make CBE manual-only by default. The branch must pass its new CI run and receive an active review before PR #66 is merged. Task 7.9 remains **not complete** until implementation verification, review, merge, and Issue #64 evidence posting are complete. Written source permissions are not claimed or implied.
