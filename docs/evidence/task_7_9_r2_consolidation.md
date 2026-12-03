# Task 7.9 — Responsible Scraping: R2 Consolidation Report

Prepared by R2 (Ali Ahmed Farag) on 2026-12-03 for Issue #64 and PR #66.

**Result: Engineering implementation PASS — ready for final R4/team review.** The team-lead operational decisions are recorded below. No written permission is claimed or implied for either source.

## 1. Team-lead operational decisions

As Team Leader, the decision is:

- **Metro Markets:** retain only the existing fixed basket of 15 public product pages, once daily at 06:00 Cairo time, with the clear `EcoPlatformBot/1.0 (student project)` User-Agent and a 2-second delay. A single bounded retry is allowed only for transient/incomplete extraction failures. HTTP 403, HTTP 429, or a detected CAPTCHA/anti-bot challenge stops immediately without retry or bypass. No proxies, User-Agent rotation, CAPTCHA solving, login/cart/checkout requests, page expansion, or increased frequency. Written permission has not been obtained; this bounded academic-project decision is not a claim of authorization. Any expansion or production/commercial use requires a separate access approval.
- **CBE:** manual-file-only by default through `OFFICIAL_FILE_PATH`. Automated HTTP download remains disabled unless access is explicitly approved and the operator deliberately sets `OFFICIAL_FILE_AUTO_DOWNLOAD=true`. A 403 is not retried or disguised as browser traffic.

An open `robots.txt` is not treated as permission. The source terms are silent on automated access; no written permission has been obtained.

## 2. Team reviews consolidated

| Role | Review evidence | R2 disposition |
|---|---|---|
| R1 — Ahmed El Sayed | Issue #64 review dated 2026-12-03: both Metro `robots.txt` files are open; Metro Terms & Conditions were read in full and contain no scraping/crawling/bot clause; contact address recorded. | Reviewed and reflected in `docs/sources.md`. Silence is not treated as permission. |
| R2 — Ali Ahmed Farag | Verified robots results, User-Agent, 2-second delay, 15-page basket, schedule, 403/429/CAPTCHA handling, retry behavior, source DAG isolation, Docker port binding and evidence publication. | Consolidated here and in `docs/sources.md`. |
| R3 — Amr Nabil | Issue #64 review: full raw HTML and DB dumps are not tracked in the repository; published HTML files are trimmed excerpts; database dumps remain excluded from Git. | Confirmed. The unused `metro_category_excerpt.html` was removed in PR #66. |
| R4 — Kareem Shehata | Issue #64 review: observed historical 120 raw rows across 15 URLs vs 7 joined successful runs, and two manual triggers about 37 seconds apart; found missing concurrency control and block retry behavior in the older code. | Current code has `max_active_runs=1`, a 15-minute Metro extraction timeout, 403/429/CAPTCHA fail-fast behavior, and complete-snapshot validation. The old raw-row mismatch remains a historical observation from pre-hardening data; it does not establish a defect in the current implementation. R4 must review the latest PR head. |
| R5 — Ahmed Hussam | Issue #64 review: no proxy/UA rotation or block-bypass configuration; found the previous 403/429 retry and missing concurrency protection. | Both findings are addressed in PR #66; CBE browser-UA disguise was removed and automated download is disabled by default. |

## 3. Engineering controls now implemented

1. **Independent source execution:** each source has its own DAG. A failed source run does not become an upstream dependency of another source DAG.
2. **Concurrency and schedule:** `max_active_runs=1` is applied by the shared DAG factory. Metro stays on its daily 06:00 Cairo schedule, with `catchup=False`, one retry for transient/incomplete extraction, and a 15-minute extraction timeout.
3. **Blocked access:** Metro HTTP 403/429 and detected CAPTCHA/challenge errors become `AirflowFailException`, so Airflow does not retry a blocked request. Ordinary transient network/incomplete-snapshot failures remain bounded and retriable.
4. **Complete-snapshot safety:** Metro validates all 15 pages before persistence. A partial network failure, non-200 response, or invalid record is not written to `raw.html_pages`. A future raw-to-staging rebuild therefore cannot mix pages from a failed partial attempt with a successful snapshot.
5. **Atomic raw persistence:** `raw_store.store_html_pages()` inserts the complete batch in one PostgreSQL transaction; any insert failure rolls the whole batch back.
6. **Failure observability:** rejected records are logged to `ops.records_rejected` before an incomplete snapshot raises `IncompleteExtractionError`. Transform/load are skipped, preserving the previous successful DWH snapshot.
7. **CBE fallback:** manual file input persists through `OFFICIAL_FILE_PATH`; automated download is off by default, and the connector uses an honest bot User-Agent if an approved operator explicitly enables it.
8. **Platform security:** Docker-published ports are bound to `127.0.0.1`; `.env` is ignored and not tracked. No proxy rotation or CAPTCHA bypass is present.
9. **Repository hygiene:** only trimmed test evidence is tracked; database dumps/raw files remain outside Git. The unused Metro category excerpt has been removed.

## 4. Verification on the current PR head

Latest fully tested code-and-documentation head: `2a1dd18290a3bff958c5ee30b390bb9f17f23f8a`. This report-only follow-up commit does not change runtime, test, Docker, or CI configuration.

- GitHub Actions PR run **#254**: success.
- GitHub Actions push run **#253**: success.
- Standard suite: **222 passed, 9 skipped**. The skipped tests are Airflow-dependent tests that are executed in the dedicated Airflow job.
- Dedicated Airflow 2.11 suite: **12 passed, 2 warnings** (Airflow deprecation warnings; no test failures).
- Ruff: passed.
- Python compile check for `src`, `dags`, and `tests`: passed.
- Airflow DAG import regression: no import errors; all four production source DAGs are present and independent.
- Metro regression tests cover 15-page basket integrity, throttling, blocked/challenge stop behavior, incomplete snapshot rejection, atomic raw persistence and rollback.
- CBE regression tests cover exact download bytes and persistence; automated CBE HTTP access remains disabled by default.
- No live CAPTCHA event or live CBE HTTP download was performed; those behaviors are covered by tests, and CBE automation is disabled in the operational configuration.

## 5. Final status

**R2 engineering work and evidence consolidation are complete.** The branch is green and PR #66 is mergeable. The only remaining project action is the final R4/team Code Review and approval on the latest PR head. Do not merge or mark Task 7.9 complete until that review is recorded.

Written source permission has not been obtained and is not represented as having been obtained. The project-lead decision deliberately freezes Metro to the existing bounded 15-page academic scope and keeps CBE manual-only; no source scope is to be expanded under this decision.
