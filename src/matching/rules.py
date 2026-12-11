"""
rules.py - Pass 2: match what pass 1 could not, using store, amount and date.

A settlement row and an order are candidates when:
  - the order's payment method can settle through that channel,
  - they are from the same store (for the bank, the store is read from the narration),
  - the settled net amount is within tolerance of the net we expect after the contracted fee,
  - the settlement date is inside the channel's delay window.

A pair is matched only if each side has exactly one candidate. Anything else goes to the
review queue with reason "ambiguous": a wrong match is worse than no match. Its sub_reason says
which way it is ambiguous:
  twin_pair           several orders fit this payment (look-alike orders)
  possible_duplicate  this payment fits one order, but that order also fits another payment

Pure function: DataFrames in, DataFrames out.
"""

import numpy as np
import pandas as pd

from src import config
from src.matching.schema import MATCH_COLUMNS, REVIEW_COLUMNS

STORE_IN_NARRATION = r"^UPI/\d{12}/(STORE\d{2})/"

# Plain-words detail for each sub_reason code of an ambiguous review row.
AMBIGUOUS_DETAIL = {
    "twin_pair": "more than one order fits store, amount and date",
    "possible_duplicate": "its only possible order also fits another payment",
}


def expected_net(amounts, fee_rates):
    """Net amount we expect after the fee and GST on the fee, each rounded to paise."""
    fee = (amounts * fee_rates).round(2)
    gst = (fee * config.GST_ON_FEE_RATE).round(2)
    return (amounts - fee - gst).round(2)


def join_ids(order_ids):
    return ", ".join(sorted(order_ids))


def payment_rows(settlements):
    """Payment rows from per-transaction channels, with the store we can read (match_store).

    match_store is empty when the bank narration was cut off before the store code.
    """
    rows = settlements[settlements["channel"].isin(config.PER_TRANSACTION_CHANNELS)
                       & (settlements["txn_type"] == "payment")].copy()
    store_from_narration = rows["narration"].str.extract(STORE_IN_NARRATION, expand=False)
    rows["match_store"] = rows["store_id"].fillna(store_from_narration)
    rows["settle_date"] = rows["settlement_ts"].dt.normalize()
    return rows[["settlement_id", "channel", "match_store", "settle_date", "settlement_ts",
                 "gross_amount", "net_amount"]]


def orders_by_channel(sales):
    """Orders, one row per channel the order could have settled through, with expected net."""
    orders = sales[sales["payment_method"].isin(list(config.CHANNELS_FOR_METHOD))].copy()
    orders["channel"] = orders["payment_method"].map(config.CHANNELS_FOR_METHOD)
    orders = orders.explode("channel")
    fee_rates = [config.FEE_RATE[channel][method]
                 for channel, method in zip(orders["channel"], orders["payment_method"])]
    orders["expected_net"] = expected_net(orders["amount"], pd.Series(fee_rates, index=orders.index))
    orders["order_date"] = orders["order_ts"].dt.normalize()
    return orders


def inside_window(pairs):
    """True where the settlement date is inside the channel's delay window (also sets delay_days)."""
    pairs["delay_days"] = (pairs["settle_date"] - pairs["order_date"]).dt.days
    window_start = pairs["channel"].map({c: w[0] for c, w in config.SETTLEMENT_WINDOW_DAYS.items()})
    window_end = pairs["channel"].map({c: w[1] for c, w in config.SETTLEMENT_WINDOW_DAYS.items()})
    return pairs["delay_days"].between(window_start, window_end)


def net_fits(pairs):
    """True where the settled net is within tolerance of the net we expect after fees."""
    return (pairs["net_amount"] - pairs["expected_net"]).abs() <= config.NET_AMOUNT_TOLERANCE


def candidate_pairs(sales, settlements):
    """Every (order, settlement row) pair that fits on channel, store, amount and date."""
    rows = payment_rows(settlements)
    orders = orders_by_channel(sales)
    pairs = orders.merge(rows, left_on=["store_id", "channel"], right_on=["match_store", "channel"])
    return pairs[inside_window(pairs) & net_fits(pairs)].copy()


def match_rules(sales, settlements):
    """Pass 2. Give it only the orders and settlement rows still unmatched after pass 1.

    Returns (matches, review_queue).
    """
    pairs = candidate_pairs(sales, settlements)

    # How many candidates does each side have?
    pairs["orders_for_settlement"] = pairs.groupby("settlement_id")["order_id"].transform("count")
    pairs["settlements_for_order"] = pairs.groupby("order_id")["settlement_id"].transform("count")
    unique = (pairs["orders_for_settlement"] == 1) & (pairs["settlements_for_order"] == 1)

    matches = pairs[unique].copy()
    matches["link_type"] = "sale"
    matches["match_pass"] = 2
    matches["confidence"] = config.CONFIDENCE["rules_unique"]
    matches["order_amount"] = matches["amount"]
    matches["settled_amount"] = matches["gross_amount"]
    matches["amount_diff"] = (matches["gross_amount"] - matches["amount"]).round(2)

    # Every settlement row with competing candidates goes to review, listing all its candidates.
    review_queue = pairs[~unique].groupby("settlement_id", as_index=False).agg(
        channel=("channel", "first"),
        store_id=("match_store", "first"),
        settlement_ts=("settlement_ts", "first"),
        settled_amount=("gross_amount", "first"),
        candidate_order_ids=("order_id", join_ids),
        candidate_count=("order_id", "count"),
    )
    review_queue["reason"] = "ambiguous"
    review_queue["sub_reason"] = np.where(review_queue["candidate_count"] > 1,
                                          "twin_pair", "possible_duplicate")
    review_queue["detail"] = review_queue["sub_reason"].map(AMBIGUOUS_DETAIL)

    return matches[MATCH_COLUMNS].reset_index(drop=True), review_queue[REVIEW_COLUMNS]
