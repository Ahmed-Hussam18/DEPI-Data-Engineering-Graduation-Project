# Task 7.9 — Responsible Scraping: R2 Consolidation Report

Prepared by R2 (Ali Ahmed Farag) on 2026-12-03/04, branch
`fix/r2-scraping-hardening` @ `444b607` (PR #66). This is the R2
consolidation required by Issue #64, recorded as a project documentation
artifact. **Honest note:** this report has not been posted as an Issue
comment yet (GitHub comments were outside the allowed workflow when it was
prepared); posting it on Issue #64 remains an open action.

**Result: Pass (implementation) — with documented pending team decisions.**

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
| CBE honest UA, no evasion, manual fallback, blocked = fail fast | `src/connectors/official_file.py`; browser `BROWSER_HEADERS` disguise removed |
| CBE successful download regression | `tests/test_official_file.py::test_download_returns_exact_response_bytes_on_http_200`, `test_fetch_writes_downloaded_bytes_to_save_dir` |
| Challenge detection zero false positives | 45 real collected pages scanned; no marker present (the word "cloudflare" alone never triggers) |
| Ports bound to 127.0.0.1 / `.env` untracked | `docker-compose.yml` (resolved config `host_ip: 127.0.0.1` ×4); `.gitignore`; `git ls-files .env` empty |
| CI | PR #66 runs #209/#211/#212: success on head `444b607` |

## Findings / follow-up

1. **Team decision PENDING (Metro):** request written permission via
   contact@metro-markets.com, or rely on the documented politeness controls.
   Recorded in `docs/sources.md` §"Pending permission decisions".
2. **R1 approval / team decision PENDING (CBE):** keep the honest automated
   attempt (currently answered 403) or remove it, leaving the manual
   `OFFICIAL_FILE_PATH` fallback as the only path. Recorded in
   `docs/sources.md`.
3. **Open question (not invented):** R4's database showed 120
   `raw.html_pages` rows (8 fetches per URL) against 7 joined
   `metro_daily` runs. R4's database is not accessible to R2; a
   SELECT-only check on this machine's production database shows a
   15-page batch with a single shared `collected_at` and **no** matching
   pipeline run - demonstrating that unlogged pre-feature collections are
   historically real, without explaining R4's case. Recorded as an open
   question in `docs/sources.md`.
4. **`tests/samples/metro_category_excerpt.html`** is an unused reference
   artifact of the original category-page verification (verified by
   repository-wide search; also flagged by R3). Retained pending a team
   decision on removal; nothing depends on it.

## Status of Task 7.9

All implementation, tests, and documentation that R2 can complete without
external authorization are complete (PR #66, green CI). The task is
**technically ready for closure but externally blocked** on:

- the explicit team decision about absent written permission (Issue #64
  closure criterion),
- R1's approval on the CBE automated attempt,
- posting this R2 consolidation as an Issue #64 comment (pending workflow
  permission),
- merging PR #66 (awaiting team review).

Task 7.9 is intentionally **not marked complete** in the master checklist.
