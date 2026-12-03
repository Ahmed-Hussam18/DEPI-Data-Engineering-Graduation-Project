# Task 7.9 — Responsible Scraping: R2 Consolidation Report

Prepared by R2 (Ali Ahmed Farag) on 2026-12-03 for Issue #64 and PR #66.

**Result: Engineering implementation PASS — ready for final R4/team review.** The team-lead operational decisions below record the position as of 2026-12-03. Metro's permission status subsequently changed; see Section 6. No written permission is claimed for CBE.

## 1. Team-lead operational decisions

As Team Leader, the decision is:

- **Metro Markets:** retain only the existing fixed basket of 15 public product pages, once daily at 06:00 Cairo time, with the clear `EcoPlatformBot/1.0 (student project)` User-Agent and a 2-second delay. A single bounded retry is allowed only for transient/incomplete extraction failures. HTTP 403, HTTP 429, or a detected CAPTCHA/anti-bot challenge stops immediately without retry or bypass. No proxies, User-Agent rotation, CAPTCHA solving, login/cart/checkout requests, page expansion, or increased frequency. As of 2026-12-03, written permission had not yet been obtained; the bounded academic-project decision recorded here was not itself an authorization. Metro's subsequent written approval is addressed in Section 6, and activity must stay within its explicit scope and conditions.
- **CBE:** manual-file-only by default through `OFFICIAL_FILE_PATH`. Automated HTTP download remains disabled unless access is explicitly approved and the operator deliberately sets `OFFICIAL_FILE_AUTO_DOWNLOAD=true`. A 403 is not retried or disguised as browser traffic.

As of 2026-12-03, an open `robots.txt` was not treated as permission and the source terms were silent on automated access. Metro's subsequent written approval is recorded in Section 6; no written permission is claimed for CBE.

## 2. Team reviews consolidated

| Role | Review evidence | R2 disposition |
|---|---|---|
| R1 — Ahmed El Sayed | Issue #64 review dated 2026-12-03: both Metro `robots.txt` files are open; Metro Terms & Conditions were read in full and contain no scraping/crawling/bot clause; contact address recorded. | Reviewed and reflected in `docs/sources.md`. Silence is not treated as permission. |
| R2 — Ali Ahmed Farag | Verified robots results, User-Agent, 2-second delay, 15-page basket, schedule, 403/429/CAPTCHA handling, retry behavior, source DAG isolation, Docker port binding and evidence publication. | Consolidated here and in `docs/sources.md`. |
| R3 — Amr Nabil | Issue #64 review: full raw HTML and DB dumps are not tracked in the repository; published HTML files are trimmed excerpts; database dumps remain excluded from Git. | Confirmed. The unused `metro_category_excerpt.html` was removed in PR #66. |
| R4 — Kareem Shehata | Issue #64 historical review plus active `APPROVED` review on PR #66 final head `1a7661be086f823c639a313eaa732b076177d252` (2026-12-03 19:48:32 UTC). | R4 approval is recorded and PR #66 was merged at 2026-12-03 19:49:30 UTC (merge commit `4e5a129b1aa37ce4424e5fc790528ffd6667200d`). The old raw-row mismatch remains a documented pre-hardening observation. |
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

**R2 engineering work and evidence consolidation are complete.** R4's active approval and the merge of PR #66 are now confirmed (details in Section 7). The engineering review gate for the scraping hardening has therefore been completed. PR #67 still has separate close-out comments to address before merge.

As of the original report date (2026-12-03), written source permission had not been obtained. The project owner now confirms that Metro Markets' written approval has been received and that its issue date, exact approved scope, and internal correspondence reference are complete and verified by the team. The private correspondence is retained internally and is not reproduced in this repository. CBE remains manual-only and no written permission for CBE is claimed.


## 6. Subsequent Metro Markets permission update

After this report was prepared on 2026-12-03, the project owner confirmed on 2026-12-04 that written permission from Metro Markets has been received. This supersedes the earlier pending-status statements for Metro only; it does not change the separate CBE decision. The approval date, exact scope, and internal correspondence reference are confirmed complete and verified by the team and are retained internally. Private correspondence is not reproduced in this repository. The existing 15-product basket and operational safeguards remain in force, and all collection must stay within the approved scope. Do not infer authorization for additional pages, higher frequency, other automated requests, or production/commercial use unless those are expressly covered.


## 7. R4 approval and PR #66 merge evidence

- Reviewer: **Kareem-Shehata (R4)**.
- Review state: **APPROVED** on the exact final PR #66 head `1a7661be086f823c639a313eaa732b076177d252`.
- Review submitted: **2026-12-03 19:48:32 UTC**.
- PR #66 merge time: **2026-12-03 19:49:30 UTC**.
- Merge commit: `4e5a129b1aa37ce4424e5fc790528ffd6667200d`.
- Final PR #66 validation: CI push run **#274** and PR run **#275** succeeded; standard suite **223 passed, 9 skipped**; dedicated Airflow suite **12 passed, 2 deprecation warnings**; Ruff and compile checks passed.

This records the review and merge state of PR #66. The project owner confirms the Metro permission metadata is complete and verified internally; private correspondence is not published. The project owner also confirmed on 2026-12-04 that the shared Drive folder's General access is Restricted and only current project-team members have access. This ACL confirmation is separate from, and is not inferred from, the archive hash verification.
