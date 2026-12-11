-- Business question: For each payment waiting in review, which orders could it belong to,
-- and how do the payment and each possible order compare?
--
-- One row per (payment in review, possible order). A payment with two possible orders
-- shows as two rows. amount_gap_rs = settled amount - order amount.

WITH candidates AS (
    SELECT settlement_id,
           UNNEST(STRING_TO_ARRAY(candidate_order_ids, ', ')) AS order_id
    FROM review_queue
)
SELECT
    q.settlement_id,
    q.channel,
    q.reason,
    q.sub_reason,
    q.store_id                        AS payment_store_id,
    q.settlement_ts,
    q.settled_amount,
    c.order_id                        AS possible_order_id,
    s.store_id                        AS order_store_id,
    s.order_ts,
    s.amount                          AS order_amount,
    s.payment_method,
    q.settled_amount - s.amount       AS amount_gap_rs,
    q.candidate_count,
    q.detail
FROM review_queue q
JOIN candidates c ON q.settlement_id = c.settlement_id
JOIN sales s      ON c.order_id = s.order_id
ORDER BY q.settlement_id, c.order_id;
