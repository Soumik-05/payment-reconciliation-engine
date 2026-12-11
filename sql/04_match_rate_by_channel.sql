-- Business question: What % of payment settlements per channel were auto-matched?

SELECT
    s.channel                                    AS channel,
    COUNT(DISTINCT s.settlement_id)              AS total_settlements,
    COUNT(DISTINCT m.settlement_id)              AS matched_settlements,
    ROUND(100.0 * COUNT(DISTINCT m.settlement_id)
          / COUNT(DISTINCT s.settlement_id), 1)  AS match_rate_pct
FROM settlements s
LEFT JOIN matches m
    ON s.settlement_id = m.settlement_id
WHERE s.txn_type = 'payment'
GROUP BY s.channel
ORDER BY match_rate_pct ASC;