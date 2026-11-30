# R2 Final Audit Evidence — 2026-11-30

## Task 4.11 — Review of rejected records and cleaning

### Evidence reviewed

- The real `metro_daily` Docker run documented in [PR #45](https://github.com/Ali-Ahmed-Farag/DEPI-Data-Engineering-Graduation-Project/pull/45) reported an empty `serving.v_rejected_summary`. No real Metro records were rejected during that run.
- The isolated integration test for task 3.8 used a deliberately malformed HTML page in the disposable `eco_r2_audit` database. It produced exactly one expected rejection with `stage = 'transform'` and reason `missing value(s): product_id, product_name, currency`. The test database was dropped and the production `eco` database was not touched.
- That synthetic failure is missing required source structure, not a numeric, Arabic-text, or unit-normalization defect in `src/common/cleaning.py`.

### Decision

No change to `cleaning.py` is justified by the evidence available: there are no real Metro cleaning rejections to reproduce, and the synthetic malformed page was rejected with the expected reason. The existing cleaning tests cover numeric, Arabic-text, and unit normalization.

Task 4.11 review is complete with **no code change warranted**. Revisit the cleaning logic when a real rejected record identifies a reproducible normalization defect.

## Task 6.6 — Product changes view using LAG

The existing SQL already provides the required window-function view:

- `sql/60_serving.sql` defines `serving.v_product_history`.
- The view calculates `pct_change` with `LAG(f.price) OVER (PARTITION BY p.product_id, s.source_name ORDER BY d.full_date)`.
- Grafana dashboard panels 8 and 9 use `serving.v_product_history` as their price-history source to rank the biggest increases and decreases over the last seven days.

The view is already in `main`; creating a duplicate view would add no value. The regression test `sql/tests/test_product_history.sql` checks the LAG behavior using three isolated dates: first observation returns NULL, 100 to 110 returns +10%, and 110 to 90 returns approximately -18.1818%. It must be run only against a disposable initialized database; it wraps all inserted rows in a transaction and rolls them back.

## Task 7.7 — Final test evidence

The latest full Python suite reported by the read-only R2 audit was **195 passed, 0 failed**. The final acceptance run must also execute the SQL regression test above in Docker and run the repository CI checks after this evidence branch is reviewed.

## Task 8.2 — Scraper and cleaning documentation

The documentation is already present in `docs/sources.md` on `main`, including the Metro source policy, selectors, product identity, parser/validator behavior, numeric and Arabic-text normalization, supported units, offline tests, staging rebuild, Cairo timestamps, deduplication, and transform rejection logging.
