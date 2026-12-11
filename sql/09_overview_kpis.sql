-- Business question: How much did we sell, and what share of orders did the engine match
-- to a payment automatically?
--
-- An order counts as auto-matched when it has a 'sale' link in matches (any pass).
-- One row; used for the headline cards on the dashboard's overview page.

SELECT
    COUNT(*)                                          AS total_orders,
    ROUND(SUM(s.amount), 2)                           AS total_sales_rs,
    COUNT(m.order_id)                                 AS auto_matched_orders,
    ROUND(100.0 * COUNT(m.order_id) / COUNT(*), 1)    AS auto_match_rate_pct,
    CAST(MIN(s.order_ts) AS DATE)                     AS first_day,
    CAST(MAX(s.order_ts) AS DATE)                     AS last_day
FROM sales s
LEFT JOIN (SELECT DISTINCT order_id FROM matches WHERE link_type = 'sale') m
    ON s.order_id = m.order_id;
