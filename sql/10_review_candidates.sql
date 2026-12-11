-- Business question: For each payment waiting in review, which orders could it belong to,
-- how do the payment and each possible order compare, and which payments must be decided
-- together?
--
-- One row per (payment in review, possible order). A payment with two possible orders
-- shows as two rows. amount_gap_rs = settled amount - order amount.
-- payment_reference and payment_narration are the payment's own text, so the explainer can
-- check whether it names the order (by the matcher's pass-1 rule).
-- decision_id groups payments that share a possible order, the same way as
-- sql/08_review_decisions.sql: every payment in a group gets the smallest settlement id
-- the group reaches.

WITH RECURSIVE
-- One row per (payment, possible order) pair.
candidates AS (
    SELECT settlement_id,
           UNNEST(STRING_TO_ARRAY(candidate_order_ids, ', ')) AS order_id
    FROM review_queue
),
-- Two payments are linked when they share a possible order (each payment links to itself).
links AS (
    SELECT DISTINCT a.settlement_id AS from_id, b.settlement_id AS to_id
    FROM candidates a
    JOIN candidates b ON a.order_id = b.order_id
),
-- Follow the links step by step until no new payment is reached.
reach (settlement_id, reached_id) AS (
    SELECT from_id, to_id FROM links
    UNION
    SELECT r.settlement_id, l.to_id
    FROM reach r
    JOIN links l ON r.reached_id = l.from_id
),
decision_of AS (
    SELECT settlement_id, MIN(reached_id) AS decision_id
    FROM reach
    GROUP BY settlement_id
)
SELECT
    d.decision_id,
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
    q.detail,
    st.reference                      AS payment_reference,
    st.narration                      AS payment_narration
FROM review_queue q
JOIN decision_of d ON q.settlement_id = d.settlement_id
JOIN candidates c  ON q.settlement_id = c.settlement_id
JOIN sales s       ON c.order_id = s.order_id
JOIN settlements st ON q.settlement_id = st.settlement_id
ORDER BY d.decision_id, q.settlement_id, c.order_id;
