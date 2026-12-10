"""
unmatched.py - lists the orders and settlement rows no pass could link, with the reason.

Pure functions: DataFrames in, DataFrames out.
"""

import numpy as np

from src import config
from src.matching.schema import UNMATCHED_SALES_COLUMNS, UNMATCHED_SETTLEMENT_COLUMNS


def review_order_ids(review_queue, reason=None):
    """Every order id listed as a candidate in the review queue (optionally for one reason)."""
    if reason is not None:
        review_queue = review_queue[review_queue["reason"] == reason]
    order_ids = set()
    for text in review_queue["candidate_order_ids"]:
        order_ids.update(text.split(", "))
    return order_ids


def find_unmatched_sales(sales, matches, review_queue):
    """Orders with no 'sale' link.

    status: in_review            one of several orders that fit a settlement row (ambiguous)
            unconfirmed          a possible settlement row exists, but the match is not proven
            batch_exception      a platform order in a payout that did not agree with POS
                                 (payouts that agree link all their orders, so every
                                 unlinked platform order is in an exception batch)
            no_settlement_found  nothing in any settlement file could be this order's payment
    """
    sold = matches.loc[matches["link_type"] == "sale", "order_id"]
    left = sales[~sales["order_id"].isin(sold)].copy()
    left["status"] = np.select(
        [left["order_id"].isin(review_order_ids(review_queue, "ambiguous")),
         left["order_id"].isin(review_order_ids(review_queue, "unconfirmed")),
         left["payment_method"].isin(list(config.PLATFORM_FOR_METHOD))],
        ["in_review", "unconfirmed", "batch_exception"],
        default="no_settlement_found",
    )
    return left[UNMATCHED_SALES_COLUMNS].reset_index(drop=True)


def find_unmatched_settlements(settlements, matches, review_queue):
    """Settlement rows not linked to any order.

    status: in_review, batch_exception (a platform payout that did not agree with POS),
            refund_no_reference / chargeback_no_reference (we cannot tell which order),
            no_order_found
    """
    left = settlements[~settlements["settlement_id"].isin(matches["settlement_id"])].copy()
    left["status"] = np.select(
        [left["settlement_id"].isin(review_queue["settlement_id"]),
         left["channel"].isin(list(config.PLATFORM_FOR_METHOD.values())),
         left["txn_type"] == "refund",
         left["txn_type"] == "chargeback"],
        ["in_review", "batch_exception", "refund_no_reference", "chargeback_no_reference"],
        default="no_order_found",
    )
    return left[UNMATCHED_SETTLEMENT_COLUMNS].reset_index(drop=True)
