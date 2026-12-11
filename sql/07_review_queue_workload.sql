-- Business question: How much manual review work does each channel create, and why?

SELECT
    channel,
    reason,
    COUNT(*)                               AS cases,
    ROUND(SUM(settled_amount), 2)          AS amount_in_review_rs,
    ROUND(AVG(candidate_count), 1)         AS avg_candidates_per_case,
    MAX(candidate_count)                   AS max_candidates
FROM review_queue
GROUP BY channel, reason
ORDER BY cases DESC;