-- Business question: What share of total sales is confirmed leakage or money at risk, and how
-- much of the confirmed leakage cannot be pinned to one channel?
--
-- Leakage and money at risk use the same reason codes as sql/05_leakage_by_channel.sql:
--   confirmed  missing, short_paid, cash_short   (money not received)
--   at risk    unconfirmed                       (a possible payment exists but is not proven)
-- 'gateway/bank' rows are UPI orders that could have been paid through either channel.

WITH leakage AS (
    SELECT
        SUM(CASE WHEN reason_code IN ('missing', 'short_paid', 'cash_short')
                 THEN ABS(amount) ELSE 0 END)                     AS confirmed_rs,
        SUM(CASE WHEN reason_code = 'unconfirmed'
                 THEN ABS(amount) ELSE 0 END)                     AS at_risk_rs,
        SUM(CASE WHEN reason_code IN ('missing', 'short_paid', 'cash_short')
                  AND channel = 'gateway/bank'
                 THEN ABS(amount) ELSE 0 END)                     AS gateway_bank_confirmed_rs
    FROM anomalies
),
sales_total AS (
    SELECT SUM(amount) AS sales_rs
    FROM sales
)
SELECT
    ROUND(s.sales_rs, 2)                                          AS total_sales_rs,
    ROUND(l.confirmed_rs, 2)                                      AS confirmed_leakage_rs,
    ROUND(100.0 * l.confirmed_rs / s.sales_rs, 2)                 AS confirmed_pct_of_sales,
    ROUND(l.at_risk_rs, 2)                                        AS at_risk_rs,
    ROUND(100.0 * l.at_risk_rs / s.sales_rs, 2)                   AS at_risk_pct_of_sales,
    ROUND(100.0 * l.gateway_bank_confirmed_rs / l.confirmed_rs, 1) AS gateway_bank_pct_of_confirmed
FROM leakage l
CROSS JOIN sales_total s;
