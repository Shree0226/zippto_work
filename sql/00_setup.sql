PRAGMA threads=1;

CREATE OR REPLACE TABLE raw_orders AS
SELECT row_number() OVER () AS file_row, *
FROM read_csv('/mnt/data/zippto_work/orders.csv', header=true, all_varchar=true);

CREATE OR REPLACE TABLE stores AS
SELECT store_id, city, night_enabled = 'True' AS night_enabled
FROM read_csv('/mnt/data/zippto_work/stores.csv', header=true, all_varchar=true);

CREATE OR REPLACE TABLE experiment AS
SELECT * FROM read_csv('/mnt/data/zippto_work/experiment_assignment.csv', header=true, all_varchar=true);

CREATE OR REPLACE TABLE orders_typed AS
SELECT
    file_row,
    order_id,
    customer_id,
    store_id,
    rider_id,
    city AS city_raw,
    CASE lower(trim(city))
        WHEN 'bengaluru' THEN 'Bengaluru'
        WHEN 'bangalore' THEN 'Bengaluru'
        WHEN 'blr' THEN 'Bengaluru'
        WHEN 'mumbai' THEN 'Mumbai'
        WHEN 'bombay' THEN 'Mumbai'
        WHEN 'gurugram' THEN 'Gurugram'
        WHEN 'gurgaon' THEN 'Gurugram'
        WHEN 'hyderabad' THEN 'Hyderabad'
        WHEN 'hyd' THEN 'Hyderabad'
        ELSE city
    END AS city,
    created_at,
    CASE
        WHEN right(created_at, 1) = 'Z'
            THEN timezone('Asia/Kolkata', strptime(created_at, '%Y-%m-%dT%H:%M:%SZ') AT TIME ZONE 'UTC')
        ELSE strptime(created_at, '%Y-%m-%d %H:%M:%S')
    END AS created_at_ist,
    source_system,
    status,
    CAST(gmv AS DOUBLE) AS gmv,
    CAST(discount AS DOUBLE) AS discount,
    CAST(delivery_fee AS DOUBLE) AS delivery_fee,
    promo_code,
    CAST(promised_minutes AS DOUBLE) AS promised_minutes,
    CAST(NULLIF(delivered_minutes, '') AS DOUBLE) AS delivered_minutes,
    is_test = 'True' AS is_test,
    right(created_at, 1) = 'Z' AS is_utc
FROM raw_orders;

CREATE OR REPLACE TABLE deduped AS
SELECT * EXCLUDE (rn)
FROM (
    SELECT *,
        row_number() OVER (
            PARTITION BY order_id
            ORDER BY
                CASE WHEN city_raw IN ('Bengaluru', 'Mumbai', 'Gurugram', 'Hyderabad') THEN 0 ELSE 1 END,
                CASE WHEN source_system = 'app' THEN 0 ELSE 1 END,
                file_row
        ) AS rn
    FROM orders_typed
)
WHERE rn = 1;

CREATE OR REPLACE TABLE clean AS
SELECT d.* REPLACE (s.city AS city), s.night_enabled
FROM deduped d
JOIN stores s USING (store_id)
WHERE NOT d.is_test;

CREATE OR REPLACE TABLE delivered AS
SELECT
    p.*,
    COALESCE(r.refund_gmv, 0) AS refund_gmv,
    (p.gmv - p.discount + COALESCE(r.refund_gmv, 0)) AS goods_base,
    0.22 * (p.gmv - p.discount + COALESCE(r.refund_gmv, 0)) + p.delivery_fee AS net_revenue,
    CASE
        WHEN hour(p.created_at_ist) IN (0, 1, 2, 3) THEN 58
        WHEN hour(p.created_at_ist) IN (4, 5, 22, 23) THEN 42
        ELSE 34
    END AS rider_cost
FROM clean p
LEFT JOIN (
    SELECT regexp_replace(order_id, '-R$', '') AS order_id, gmv AS refund_gmv
    FROM clean
    WHERE status = 'REFUNDED'
) r USING (order_id)
WHERE p.status = 'DELIVERED';

CREATE OR REPLACE TABLE delivered_econ AS
SELECT
    *,
    net_revenue - rider_cost - 7 AS variable_cm,
    gmv + refund_gmv AS net_gmv,
    hour(created_at_ist) < 4 AS is_night,
    created_at_ist >= TIMESTAMP '2026-09-28 00:00:00' AS since_launch,
    delivered_minutes <= promised_minutes AS on_time
FROM delivered;

CREATE OR REPLACE TABLE night_dates AS
SELECT unnest(generate_series(
    DATE '2026-09-28',
    (SELECT max(CAST(created_at_ist AS DATE)) FROM clean),
    INTERVAL 1 DAY
)) AS order_date;

CREATE OR REPLACE TABLE store_nights AS
SELECT s.store_id, s.city, d.order_date, 2300.0 AS store_cost
FROM stores s
CROSS JOIN night_dates d
WHERE s.night_enabled;
