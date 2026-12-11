-- Business question: How many separate review decisions are waiting, how hard is each kind,
-- and how many arrive per week, so a finance team can plan reviewer time?
--
-- review_queue has one row per payment. Payments that share a possible order must be decided
-- together, so they are grouped into one decision. Each decision is then given a tier:
--   1 quick confirm   one payment, one possible order, amount fits: a yes/no check
--   2 pairing only    as many payments as orders and every amount fits: the totals are right
--                     whichever way they are paired, only the labels are unknown
--   3 money question  more payments than orders (possible duplicate), more orders than
--                     payments (an order is unpaid), or an amount that differs
--
-- One result, five breakdowns (see the "breakdown" column):
--   total, by tier, by tier and channel, by month, by month and tier.
-- pct_of_all_decisions is each row's share of all decisions (100.0 on the total row).
-- decisions_per_week uses the length of the sales period; it is left empty for month rows.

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
-- Every payment in a group gets the same decision id: the smallest settlement id it reaches.
decision_of AS (
    SELECT settlement_id, MIN(reached_id) AS decision_id
    FROM reach
    GROUP BY settlement_id
),
payments_per_decision AS (
    SELECT d.decision_id,
           COUNT(*)                                          AS payments,
           SUM(q.settled_amount)                             AS amount,
           MAX(CASE WHEN q.sub_reason = 'amount_differs' THEN 1 ELSE 0 END) AS amount_differs,
           STRING_AGG(DISTINCT q.channel, '/' ORDER BY q.channel) AS channels,
           CAST(DATE_TRUNC('month', MIN(q.settlement_ts)) AS DATE) AS month
    FROM review_queue q
    JOIN decision_of d ON q.settlement_id = d.settlement_id
    GROUP BY d.decision_id
),
orders_per_decision AS (
    SELECT d.decision_id, COUNT(DISTINCT c.order_id) AS orders
    FROM candidates c
    JOIN decision_of d ON c.settlement_id = d.settlement_id
    GROUP BY d.decision_id
),
decisions AS (
    SELECT p.decision_id, p.payments, o.orders, p.amount, p.channels, p.month,
           CASE WHEN p.amount_differs = 1 OR p.payments <> o.orders THEN '3 money question'
                WHEN p.payments = 1                                THEN '1 quick confirm'
                ELSE '2 pairing only'
           END AS tier
    FROM payments_per_decision p
    JOIN orders_per_decision o ON p.decision_id = o.decision_id
),
-- Length of the sales period in weeks, to turn counts into a weekly rate.
period AS (
    SELECT (MAX(CAST(order_ts AS DATE)) - MIN(CAST(order_ts AS DATE)) + 1) / 7.0 AS weeks
    FROM sales
)
SELECT
    CASE WHEN GROUPING(tier) = 1 AND GROUPING(month) = 1 THEN 'total'
         WHEN GROUPING(tier) = 1                         THEN 'by month'
         WHEN GROUPING(channels) = 0                     THEN 'by tier and channel'
         WHEN GROUPING(month) = 0                        THEN 'by month and tier'
         ELSE 'by tier'
    END                                     AS breakdown,
    tier,
    channels                                AS channel,
    month,
    COUNT(*)                                AS decisions,
    ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM decisions), 1) AS pct_of_all_decisions,
    SUM(payments)                           AS payments,
    ROUND(SUM(amount), 2)                   AS amount_rs,
    CASE WHEN GROUPING(month) = 1
         THEN ROUND(COUNT(*) / MAX(weeks), 1)
    END                                     AS decisions_per_week
FROM decisions
CROSS JOIN period
GROUP BY GROUPING SETS ((), (tier), (tier, channels), (month), (month, tier))
ORDER BY breakdown, tier, channel, month;
