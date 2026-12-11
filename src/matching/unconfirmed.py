"""
unconfirmed.py - for orders no pass could settle, look for a *possible* settlement row.

Runs after passes 1-4, on the orders still without a sale link (and not already in review)
and the payment rows still unused. A row is a plausible candidate for an order when it is
in a channel the order could use, inside that channel's delay window, and either:

  - narration_truncated: the bank narration was cut off before the store code, but the
    amount fits the order (same test as pass 2), or
  - amount_differs: same store, no order reference, gross within
    PLAUSIBLE_AMOUNT_GAP_RATE of the order amount (a short or over payment, perhaps).

Plausible is not proven, so nothing is matched here. Each candidate row goes to the review
queue with reason "unconfirmed" and every order it might belong to. Orders with at least
one candidate are reported as "unconfirmed"; orders with none are truly "missing".

Pure function: DataFrames in, DataFrame out.
"""

import numpy as np

from src import config
from src.matching import rules
from src.matching.schema import REVIEW_COLUMNS

# Plain-words detail for each sub_reason code of an unconfirmed review row.
UNCONFIRMED_DETAIL = {
    "narration_truncated": "store not readable in narration; amount and date fit",
    "amount_differs": "same store and date window; amount differs and no order reference",
}


def plausible_pairs(orders, settlements):
    """Every (order, settlement row) pair that is plausible but could not be proven."""
    rows = rules.payment_rows(settlements)
    pairs = rules.orders_by_channel(orders).merge(rows, on="channel")
    pairs = pairs[rules.inside_window(pairs)].copy()

    store_unknown = pairs["match_store"].isna()
    same_store = pairs["match_store"] == pairs["store_id"]
    gross_close = ((pairs["gross_amount"] - pairs["amount"]).abs()
                   <= config.PLAUSIBLE_AMOUNT_GAP_RATE * pairs["amount"])

    pairs["sub_reason"] = np.select(
        [store_unknown & rules.net_fits(pairs), same_store & gross_close],
        ["narration_truncated", "amount_differs"],
        default="",
    )
    return pairs[pairs["sub_reason"] != ""]


def find_unconfirmed(orders, settlements):
    """Review rows (reason "unconfirmed"), one per candidate settlement row, listing its orders.

    orders:      orders with no sale link and not already in review
    settlements: settlement rows not linked and not already in review
    """
    pairs = plausible_pairs(orders, settlements)
    review = pairs.groupby("settlement_id", as_index=False).agg(
        channel=("channel", "first"),
        store_id=("match_store", "first"),
        settlement_ts=("settlement_ts", "first"),
        settled_amount=("gross_amount", "first"),
        candidate_order_ids=("order_id", rules.join_ids),
        candidate_count=("order_id", "count"),
        sub_reason=("sub_reason", "first"),   # a row is either cut off or same-store, never both
    )
    review["reason"] = "unconfirmed"
    review["detail"] = review["sub_reason"].map(UNCONFIRMED_DETAIL)
    return review[REVIEW_COLUMNS]
