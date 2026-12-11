-- Business question: which review decisions are waiting, and what tier, channel and review
-- reason does each one have?
--
-- One row per decision. Same grouping and tiers as sql/08_review_decisions.sql: payments that
-- share a possible order form one decision, whose id is the smallest settlement id it reaches.
-- Used to pick a stratified sample of decisions for checking the AI explanations.
--   tier            1 quick confirm, 2 pairing only, 3 money question (see sql/08)
--   channels        the payments' channels, e.g. gateway, or bank/gateway when mixed
--   review_reasons  the payments' sub_reason values, comma separated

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
),
payments_per_decision AS (
    SELECT d.decision_id,
           COUNT(*)                                                    AS payments,
           SUM(q.settled_amount)                                       AS amount,
           MAX(CASE WHEN q.sub_reason = 'amount_differs' THEN 1 ELSE 0 END) AS amount_differs,
           STRING_AGG(DISTINCT q.channel, '/' ORDER BY q.channel)      AS channels,
           STRING_AGG(DISTINCT q.sub_reason, ', ' ORDER BY q.sub_reason) AS review_reasons
    FROM review_queue q
    JOIN decision_of d ON q.settlement_id = d.settlement_id
    GROUP BY d.decision_id
),
orders_per_decision AS (
    SELECT d.decision_id, COUNT(DISTINCT c.order_id) AS orders
    FROM candidates c
    JOIN decision_of d ON c.settlement_id = d.settlement_id
    GROUP BY d.decision_id
)
SELECT
    p.decision_id,
    CASE WHEN p.amount_differs = 1 OR p.payments <> o.orders THEN '3 money question'
         WHEN p.payments = 1                                THEN '1 quick confirm'
         ELSE '2 pairing only'
    END                     AS tier,
    p.channels,
    p.review_reasons,
    p.payments,
    o.orders,
    p.amount                AS amount_rs
FROM payments_per_decision p
JOIN orders_per_decision o ON p.decision_id = o.decision_id
ORDER BY p.decision_id;
