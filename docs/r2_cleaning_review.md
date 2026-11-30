# R2 Cleaning Review — 2026-11-30

## Scope

Task 4.11 requires reviewing `ops.records_rejected` and improving the Metro cleaning logic when real rejected records show a reproducible cleaning defect.

## Evidence reviewed

- The real `metro_daily` Docker run documented in [PR #45](https://github.com/Ali-Ahmed-Farag/DEPI-Data-Engineering-Graduation-Project/pull/45) reported an empty `serving.v_rejected_summary`. No real Metro records were rejected during that run.
- The isolated integration test for task 3.8 used a deliberately malformed HTML page in the disposable `eco_r2_audit` database. It produced exactly one expected rejection with `stage = 'transform'` and reason `missing value(s): product_id, product_name, currency`. The test database was dropped and the production `eco` database was not touched.
- That synthetic failure is missing required source structure, not a numeric, Arabic-text, or unit-normalization defect in `src/common/cleaning.py`.

## Decision

No change to `cleaning.py` is justified by the evidence available: there are no real Metro cleaning rejections to reproduce, and the synthetic malformed page was rejected with the expected reason. The existing cleaning test coverage remains the regression evidence for numeric, Arabic-text, and unit normalization.

Task 4.11 review is complete with **no code change warranted**. Revisit the cleaning logic when a real rejected record identifies a reproducible normalization defect.
