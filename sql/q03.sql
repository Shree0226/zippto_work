SELECT round(100.0 * avg(CASE WHEN is_night THEN 1 ELSE 0 END), 2) AS night_share_pct
        FROM delivered_econ
        WHERE since_launch;
