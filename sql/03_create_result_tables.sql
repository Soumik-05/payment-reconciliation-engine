-- Business question: which sales are settled, which are not, and what went wrong?
--
-- Creates the matcher's output tables. Dropped and recreated on every run so the pipeline
-- can be re-run from scratch. Standard SQL types only (portable to PostgreSQL).

-- One row per link between an order and a settlement row (or payout / deposit).
DROP TABLE IF EXISTS matches;
CREATE TABLE matches (
    order_id        VARCHAR(20)    NOT NULL,
    settlement_id   VARCHAR(30)    NOT NULL,
    channel         VARCHAR(10)    NOT NULL,
    store_id        VARCHAR(10),
    link_type       VARCHAR(12)    NOT NULL,  -- sale, duplicate, refund, chargeback
    match_pass      INTEGER        NOT NULL,  -- 1 exact, 2 rules, 3 batch, 4 cash
    confidence      DECIMAL(4,2)   NOT NULL,
    order_amount    DECIMAL(12,2),
    settled_amount  DECIMAL(12,2),            -- NULL when one row covers many orders
    amount_diff     DECIMAL(12,2),            -- settled_amount - order_amount
    delay_days      INTEGER                   -- settlement date - order date
);

-- Settlement rows a person must decide on: more than one order fits (ambiguous), or the row
-- may belong to an otherwise-missing order but the match cannot be proven (unconfirmed).
DROP TABLE IF EXISTS review_queue;
CREATE TABLE review_queue (
    settlement_id        VARCHAR(30)    NOT NULL,
    channel              VARCHAR(10)    NOT NULL,
    store_id             VARCHAR(10),             -- NULL when the narration hides the store
    settlement_ts        TIMESTAMP,
    settled_amount       DECIMAL(12,2),
    candidate_order_ids  VARCHAR(500),
    candidate_count      INTEGER,
    reason               VARCHAR(20)    NOT NULL, -- ambiguous, unconfirmed
    sub_reason           VARCHAR(30)    NOT NULL, -- twin_pair, possible_duplicate,
                                                  -- narration_truncated, amount_differs
    detail               VARCHAR(100)             -- the sub_reason in plain words
);

-- Orders with no sale link, and why.
DROP TABLE IF EXISTS unmatched_sales;
CREATE TABLE unmatched_sales (
    order_id        VARCHAR(20)    NOT NULL,
    store_id        VARCHAR(10)    NOT NULL,
    order_ts        TIMESTAMP      NOT NULL,
    amount          DECIMAL(12,2)  NOT NULL,
    payment_method  VARCHAR(10)    NOT NULL,
    status          VARCHAR(30)    NOT NULL  -- in_review, unconfirmed, batch_exception,
                                             -- no_settlement_found
);

-- Settlement rows linked to no order, and why.
DROP TABLE IF EXISTS unmatched_settlements;
CREATE TABLE unmatched_settlements (
    settlement_id  VARCHAR(30)    NOT NULL,
    channel        VARCHAR(10)    NOT NULL,
    txn_type       VARCHAR(12),
    store_id       VARCHAR(10),
    settlement_ts  TIMESTAMP,
    gross_amount   DECIMAL(12,2),
    net_amount     DECIMAL(12,2),
    reference      VARCHAR(50),
    narration      VARCHAR(100),
    status         VARCHAR(30)    NOT NULL
);

-- Swiggy / Zomato payout weeks whose totals do not agree with POS (or include refunds).
DROP TABLE IF EXISTS batch_exceptions;
CREATE TABLE batch_exceptions (
    settlement_id     VARCHAR(30),            -- NULL when no payout arrived for the week
    channel           VARCHAR(10)    NOT NULL,
    store_id          VARCHAR(10)    NOT NULL,
    period_start      DATE           NOT NULL,
    period_end        DATE,
    payout_orders     INTEGER,
    pos_orders        INTEGER,
    order_count_diff  INTEGER,
    payout_gross      DECIMAL(12,2),
    pos_gross         DECIMAL(12,2),
    gross_diff        DECIMAL(12,2),
    refund_deducted   DECIMAL(12,2),
    flags             VARCHAR(100)   NOT NULL
);

-- Every problem found, with a reason code.
DROP TABLE IF EXISTS anomalies;
CREATE TABLE anomalies (
    reason_code    VARCHAR(20)    NOT NULL,  -- duplicate, short_paid, over_paid, delayed,
                                             -- missing, unconfirmed, refund, chargeback,
                                             -- cash_short
    channel        VARCHAR(20),
    store_id       VARCHAR(10),
    order_id       VARCHAR(20),              -- NULL for payout- or deposit-level problems
    settlement_id  VARCHAR(30),
    amount         DECIMAL(12,2),
    detail         VARCHAR(200)
);
