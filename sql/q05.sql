SELECT
            round(100.0 * avg(CASE WHEN is_night THEN CAST(on_time AS INTEGER) END), 2) AS night_ontime_pct,
            round(100.0 * avg(CASE WHEN NOT is_night THEN CAST(on_time AS INTEGER) END), 2) AS day_ontime_pct
        FROM delivered_econ
        WHERE since_launch;
