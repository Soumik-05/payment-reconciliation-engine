-- Business question: How long does each channel take to pay us after a sale?

SELECT
    channel,
    COUNT(*)                                          AS matched_payments,
    ROUND(AVG(delay_days), 2)                         AS avg_delay_days,
    MAX(delay_days)                                   AS max_delay_days,
    ROUND(100.0 * COUNT(CASE WHEN delay_days > 2 THEN 1 END)
          / COUNT(*), 1)                              AS pct_slower_than_2_days
FROM matches
WHERE link_type = 'sale'
GROUP BY channel
ORDER BY avg_delay_days DESC;
