"""
schema.py - the columns of every table the matcher produces, in database order.

Keeping them in one place means every pass returns the same shape, and the order
matches sql/03_create_result_tables.sql.
"""

MATCH_COLUMNS = [
    "order_id", "settlement_id", "channel", "store_id",
    "link_type",        # sale, duplicate, refund, chargeback
    "match_pass",       # 1 exact, 2 rules, 3 batch, 4 cash
    "confidence",
    "order_amount", "settled_amount",
    "amount_diff",      # settled_amount - order_amount (sale and duplicate links only)
    "delay_days",       # settlement date - order date
]

REVIEW_COLUMNS = [
    "settlement_id", "channel", "store_id", "settlement_ts", "settled_amount",
    "candidate_order_ids", "candidate_count",
    "reason",           # ambiguous, unconfirmed
    "sub_reason",       # twin_pair, possible_duplicate, narration_truncated, amount_differs
    "detail",           # the sub_reason in plain words
]

UNMATCHED_SALES_COLUMNS = [
    "order_id", "store_id", "order_ts", "amount", "payment_method", "status",
]

UNMATCHED_SETTLEMENT_COLUMNS = [
    "settlement_id", "channel", "txn_type", "store_id", "settlement_ts",
    "gross_amount", "net_amount", "reference", "narration", "status",
]

BATCH_COLUMNS = [
    "settlement_id", "channel", "store_id", "period_start", "period_end",
    "payout_orders", "pos_orders", "order_count_diff",
    "payout_gross", "pos_gross", "gross_diff", "refund_deducted", "flags",
]

CASH_COLUMNS = [
    "settlement_id", "store_id", "business_date", "pos_orders",
    "pos_cash", "deposited", "difference", "status",
]

ANOMALY_COLUMNS = [
    "reason_code", "channel", "store_id", "order_id", "settlement_id", "amount", "detail",
]
