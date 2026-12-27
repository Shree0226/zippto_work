SELECT city, round(sum(net_gmv), 2) AS net_gmv
        FROM delivered_econ
        WHERE since_launch
        GROUP BY city
        ORDER BY net_gmv DESC;
