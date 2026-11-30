-- test_product_history.sql
-- R2 task 6.6 verification: serving.v_product_history uses LAG to calculate
-- day-over-day percentage change for each product/source.
-- Run only in a disposable initialized database, e.g. eco_r2_audit.
-- All inserted rows are rolled back.

\set ON_ERROR_STOP on
\echo '== product history / LAG test: start =='
BEGIN;

WITH new_product AS (
    INSERT INTO dwh.dim_product
        (product_id, name, category, unit, valid_from, is_current)
    VALUES
        ('R2-LAG-TEST-001', 'R2 LAG test product', 'Test', 'kg',
         DATE '2026-11-27', TRUE)
    RETURNING product_key
),
source_row AS (
    SELECT source_key
    FROM dwh.dim_source
    WHERE source_name = 'static_site'
),
test_prices(full_date, price) AS (
    VALUES
        (DATE '2026-11-27', 100.00::numeric),
        (DATE '2026-11-28', 110.00::numeric),
        (DATE '2026-11-29', 90.00::numeric)
)
INSERT INTO dwh.fact_price (product_key, source_key, date_key, price)
SELECT p.product_key, s.source_key, d.date_key, t.price
FROM new_product p
CROSS JOIN source_row s
CROSS JOIN test_prices t
JOIN dwh.dim_date d ON d.full_date = t.full_date;

DO $$
DECLARE
    v_first NUMERIC;
    v_second NUMERIC;
    v_third NUMERIC;
    v_rows INTEGER;
BEGIN
    SELECT COUNT(*)
    INTO v_rows
    FROM serving.v_product_history
    WHERE product_id = 'R2-LAG-TEST-001'
      AND source = 'static_site';

    ASSERT v_rows = 3,
        'Expected exactly 3 product-history rows, got ' || v_rows;

    SELECT pct_change INTO v_first
    FROM serving.v_product_history
    WHERE product_id = 'R2-LAG-TEST-001'
      AND source = 'static_site'
      AND price_date = DATE '2026-11-27';

    ASSERT v_first IS NULL,
        'The first observation must have no previous price';

    SELECT pct_change INTO v_second
    FROM serving.v_product_history
    WHERE product_id = 'R2-LAG-TEST-001'
      AND source = 'static_site'
      AND price_date = DATE '2026-11-28';

    ASSERT ABS(v_second - 0.10) < 0.000001,
        'Expected +10% day-over-day change, got ' || v_second;

    SELECT pct_change INTO v_third
    FROM serving.v_product_history
    WHERE product_id = 'R2-LAG-TEST-001'
      AND source = 'static_site'
      AND price_date = DATE '2026-11-29';

    ASSERT ABS(v_third - (-0.1818181818)) < 0.000001,
        'Expected approximately -18.1818% day-over-day change, got ' || v_third;
END $$;

\echo 'PASS: v_product_history LAG returns NULL, +10%, and approximately -18.1818%.'
ROLLBACK;
\echo '== product history / LAG test: PASSED (all test rows rolled back) =='
