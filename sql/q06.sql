WITH costs AS (
            SELECT
                (SELECT sum(store_cost) FROM store_nights) AS night_store_cost,
                sum(CASE WHEN is_night THEN variable_cm END) AS night_variable_cm,
                sum(CASE WHEN NOT is_night THEN variable_cm END) AS day_variable_cm,
                sum(CASE WHEN is_night THEN 1 ELSE 0 END) AS night_orders,
                sum(CASE WHEN NOT is_night THEN 1 ELSE 0 END) AS day_orders
            FROM delivered_econ
            WHERE since_launch
        )
        SELECT
            round((night_variable_cm - night_store_cost) / night_orders, 2) AS night_cm_per_order,
            round(day_variable_cm / day_orders, 2) AS day_cm_per_order
        FROM costs;
