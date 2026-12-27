SELECT
            round(100.0 * abs(sum(CASE WHEN is_night THEN refund_gmv END))
                / sum(CASE WHEN is_night THEN gmv END), 2) AS night_refund_rate_pct,
            round(100.0 * abs(sum(CASE WHEN NOT is_night THEN refund_gmv END))
                / sum(CASE WHEN NOT is_night THEN gmv END), 2) AS day_refund_rate_pct
        FROM delivered_econ
        WHERE since_launch;
