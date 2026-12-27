WITH city_cost AS (
            SELECT city, sum(store_cost) AS night_store_cost
            FROM store_nights
            GROUP BY city
        ),
        city_orders AS (
            SELECT city,
                   sum(variable_cm) AS variable_cm,
                   count(*) AS orders
            FROM delivered_econ
            WHERE since_launch AND is_night
            GROUP BY city
        )
        SELECT o.city,
               round((o.variable_cm - c.night_store_cost) / o.orders, 2) AS night_cm_per_order
        FROM city_orders o
        JOIN city_cost c USING (city)
        ORDER BY night_cm_per_order ASC
        LIMIT 1;
