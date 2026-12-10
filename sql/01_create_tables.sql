-- Business question: what shape must sales and settlement data have so that every
-- payment channel can be compared like-for-like?
--
-- Creates the core tables used for matching. Standard SQL types only (portable to PostgreSQL).
-- Money is DECIMAL(12,2) rupees. Moments in time are TIMESTAMP, calendar periods are DATE.
-- The ground-truth answer key is deliberately NOT stored in this database.

-- Store master: our store id plus the id each channel uses for the same store.
CREATE TABLE stores (
    store_id              VARCHAR(10)  NOT NULL PRIMARY KEY,
    store_name            VARCHAR(60),
    store_format          VARCHAR(10),
    city                  VARCHAR(60),
    store_manager         VARCHAR(60),
    wallet_outlet_id      VARCHAR(20),
    swiggy_restaurant_id  VARCHAR(20),
    zomato_res_id         VARCHAR(20)
);

-- POS sales ledger: our own system of record, so order_id must be unique.
CREATE TABLE sales (
    order_id        VARCHAR(20)    NOT NULL PRIMARY KEY,
    store_id        VARCHAR(10)    NOT NULL,
    order_ts        TIMESTAMP      NOT NULL,
    amount          DECIMAL(12,2)  NOT NULL,
    payment_method  VARCHAR(10)    NOT NULL,
    customer_ref    VARCHAR(20)
);

-- Every settlement file in one standard shape. No primary key on purpose:
-- channel files are external and may contain duplicates, which we want to see, not reject.
CREATE TABLE settlements (
    settlement_id  VARCHAR(30)    NOT NULL,  -- the channel's own row id
    channel        VARCHAR(10)    NOT NULL,  -- gateway, wallet, bank, swiggy, zomato, cash
    txn_type       VARCHAR(12),              -- payment, refund, chargeback, payout, deposit
    store_id       VARCHAR(10),              -- our STOREnn id (NULL for bank: it is in the narration)
    txn_ts         TIMESTAMP,                -- when the customer paid, if the file says
    settlement_ts  TIMESTAMP,                -- when the money was settled / paid out / deposited
    gross_amount   DECIMAL(12,2),            -- amount before the channel's deductions
    fee            DECIMAL(12,2),            -- channel's fee or commission, including GST on it
    net_amount     DECIMAL(12,2),            -- amount actually paid to us
    reference      VARCHAR(50),              -- our order_id, when the channel sends it back
    narration      VARCHAR(100),             -- free text description (bank statement)
    batch_id       VARCHAR(30),              -- settlement batch or payout id
    period_start   DATE,                     -- first business day covered (payouts, cash)
    period_end     DATE,                     -- last business day covered (payouts, cash)
    order_count    INTEGER,                  -- orders the channel says the row covers (payouts)
    source_file    VARCHAR(40)    NOT NULL   -- raw file the row came from
);
