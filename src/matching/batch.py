"""
batch.py - Pass 3: Swiggy / Zomato weekly payouts.

A payout row covers one store's orders for one week (Monday to Sunday), so single orders
cannot be matched row by row. Instead, per store and week, we compare the platform's
order count and gross with our POS:
  over_count     platform counts more orders than POS -> likely a duplicate
  under_count    platform counts fewer orders than POS -> likely a missing order
  missing_payout POS has orders but there is no payout at all
  amount_gap     same count but a different gross -> an amount mismatch
  refund         refunds were deducted from the payout (gross - fee - net > 0)

Orders are linked to a payout only when its count and gross agree with POS. When they do not,
we cannot tell which order is at fault, so none are linked (a wrong match is worse than none).

Pure function: DataFrames in, DataFrames out.
"""

import pandas as pd

from src import config
from src.matching.schema import BATCH_COLUMNS, MATCH_COLUMNS

FLAG_NAMES = ["missing_payout", "over_count", "under_count", "amount_gap", "refund"]
WEEK_KEYS = ["channel", "store_id", "period_start"]


def week_start(timestamps):
    """The Monday of each timestamp's week, at midnight."""
    return timestamps.dt.normalize() - pd.to_timedelta(timestamps.dt.day_of_week, unit="D")


def join_flags(flag_table):
    """Turn True/False flag columns into text like 'over_count,refund'."""
    labels = []
    for row in flag_table[FLAG_NAMES].itertuples(index=False):
        labels.append(",".join(name for name, is_set in zip(FLAG_NAMES, row) if is_set))
    return labels


def check_batches(sales, settlements):
    """Returns (matches for orders in payouts that agree with POS, batch_exceptions)."""
    # POS side: platform orders per store per week.
    pos = sales[sales["payment_method"].isin(list(config.PLATFORM_FOR_METHOD))].copy()
    pos["channel"] = pos["payment_method"].map(config.PLATFORM_FOR_METHOD)
    pos["period_start"] = week_start(pos["order_ts"])
    pos_weeks = pos.groupby(WEEK_KEYS, as_index=False).agg(
        pos_orders=("order_id", "count"), pos_gross=("amount", "sum"))

    # Platform side: one payout row per store per week.
    payouts = settlements[settlements["channel"].isin(list(config.PLATFORM_FOR_METHOD.values()))]
    payouts = payouts[["settlement_id", "channel", "store_id", "period_start", "period_end",
                       "settlement_ts", "order_count", "gross_amount", "fee", "net_amount"]]

    weeks = payouts.merge(pos_weeks, on=WEEK_KEYS, how="outer")
    weeks["payout_orders"] = weeks["order_count"].fillna(0).astype(int)
    weeks["pos_orders"] = weeks["pos_orders"].fillna(0).astype(int)
    weeks["order_count_diff"] = weeks["payout_orders"] - weeks["pos_orders"]
    weeks["payout_gross"] = weeks["gross_amount"].fillna(0).round(2)
    weeks["pos_gross"] = weeks["pos_gross"].fillna(0).round(2)
    weeks["gross_diff"] = (weeks["payout_gross"] - weeks["pos_gross"]).round(2)
    weeks["refund_deducted"] = (weeks["gross_amount"] - weeks["fee"]
                                - weeks["net_amount"]).round(2).fillna(0)

    has_payout = weeks["settlement_id"].notna()
    count_diff = weeks["order_count_diff"]
    gross_agrees = weeks["gross_diff"].abs() <= config.BATCH_AMOUNT_TOLERANCE
    weeks["missing_payout"] = ~has_payout
    weeks["over_count"] = has_payout & (count_diff > 0)
    weeks["under_count"] = has_payout & (count_diff < 0)
    weeks["amount_gap"] = has_payout & (count_diff == 0) & ~gross_agrees
    weeks["refund"] = weeks["refund_deducted"] > config.BATCH_AMOUNT_TOLERANCE
    # dtype="str" keeps the column text even when there are no weeks at all.
    weeks["flags"] = pd.Series(join_flags(weeks), index=weeks.index, dtype="str")

    # Link orders only in payouts whose count and gross agree with POS.
    clean = weeks[has_payout & (count_diff == 0) & gross_agrees]
    matches = pos.merge(clean[WEEK_KEYS + ["settlement_id", "settlement_ts"]], on=WEEK_KEYS)
    matches["link_type"] = "sale"
    matches["match_pass"] = 3
    matches["confidence"] = config.CONFIDENCE["batch_clean"]
    matches["order_amount"] = matches["amount"]
    matches["settled_amount"] = None   # one payout covers many orders
    matches["amount_diff"] = None
    matches["delay_days"] = (matches["settlement_ts"].dt.normalize()
                             - matches["order_ts"].dt.normalize()).dt.days

    exceptions = weeks[weeks["flags"] != ""]
    return matches[MATCH_COLUMNS], exceptions[BATCH_COLUMNS].reset_index(drop=True)
