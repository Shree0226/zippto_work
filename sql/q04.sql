SELECT
            round(avg(CASE WHEN is_night THEN gmv END), 2) AS night_aov,
            round(avg(CASE WHEN NOT is_night THEN gmv END), 2) AS day_aov
        FROM delivered_econ
        WHERE since_launch;
