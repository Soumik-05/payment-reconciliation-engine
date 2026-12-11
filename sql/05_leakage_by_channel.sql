-- Business question: How much money is lost or at risk in each channel?

SELECT
    channel,
    SUM(CASE WHEN reason_code IN ('missing', 'short_paid', 'cash_short')
             THEN ABS(amount) ELSE 0 END)              AS confirmed_leakage_rs,
    SUM(CASE WHEN reason_code = 'unconfirmed'
             THEN ABS(amount) ELSE 0 END)              AS at_risk_rs,
    COUNT(CASE WHEN reason_code IN ('missing', 'short_paid', 'cash_short')
               THEN 1 END)                             AS leakage_cases
FROM anomalies
GROUP BY channel
ORDER BY confirmed_leakage_rs DESC;