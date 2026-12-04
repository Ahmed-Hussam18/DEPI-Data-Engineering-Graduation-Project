\set ON_ERROR_STOP on

BEGIN;
SET LOCAL ROLE etl_user;
LOCK TABLE dwh.basket_weights IN SHARE ROW EXCLUSIVE MODE;

-- Keep the original slot weight, including when a seed rerun added 2895.
WITH previous_slot AS (
    DELETE FROM dwh.basket_weights
    WHERE product_id = '1671'
    RETURNING weight
)
INSERT INTO dwh.basket_weights (product_id, weight)
SELECT '2895', weight FROM previous_slot
ON CONFLICT (product_id) DO UPDATE SET weight = EXCLUDED.weight;

DO $$
BEGIN
    IF (SELECT count(*) FROM dwh.basket_weights) <> 15
       OR NOT EXISTS (SELECT 1 FROM dwh.basket_weights WHERE product_id = '2895') THEN
        RAISE EXCEPTION 'Expected the 15-product basket with product 2895';
    END IF;
END $$;

COMMIT;
