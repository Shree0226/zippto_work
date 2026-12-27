WITH night AS (
            SELECT customer_id, count(*) AS night_orders
            FROM delivered_econ
            WHERE since_launch AND is_night
            GROUP BY customer_id
        ),
        rates AS (
            SELECT e.experiment_group,
                   count(*) AS assigned_users,
                   coalesce(sum(n.night_orders), 0) AS night_orders,
                   coalesce(sum(n.night_orders), 0) * 1.0 / count(*) AS per_user
            FROM experiment e
            LEFT JOIN night n USING (customer_id)
            GROUP BY e.experiment_group
        )
        SELECT
            max(CASE WHEN experiment_group = 'free_delivery' THEN round(per_user, 4) END) AS free_per_user,
            max(CASE WHEN experiment_group = 'control' THEN round(per_user, 4) END) AS control_per_user,
            round(100.0 * (
                max(CASE WHEN experiment_group = 'free_delivery' THEN per_user END)
                / max(CASE WHEN experiment_group = 'control' THEN per_user END) - 1
            ), 2) AS lift_pct
        FROM rates;
