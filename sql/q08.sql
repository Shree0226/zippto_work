WITH counts AS (
            SELECT customer_id, count(*) AS night_orders
            FROM delivered_econ
            WHERE since_launch AND is_night
            GROUP BY customer_id
        )
        SELECT round(100.0 * avg(CASE WHEN night_orders >= 2 THEN 1 ELSE 0 END), 2) AS night_repeat_rate_pct
        FROM counts;
