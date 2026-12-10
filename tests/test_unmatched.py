"""Tests for src/matching/unmatched.py."""

import pandas as pd

from src.matching import unmatched
from src.matching.schema import MATCH_COLUMNS, REVIEW_COLUMNS
from tests.factories import make_sales, make_settlements


def order(order_id, method):
    return {"order_id": order_id, "store_id": "STORE01", "order_ts": "2026-01-05 10:00",
            "amount": 100.00, "payment_method": method}


SALES = make_sales([order("ORD1", "CARD"), order("ORD2", "CARD"),
                    order("ORD3", "SWIGGY"), order("ORD4", "UPI"), order("ORD5", "UPI")])
MATCHES = pd.DataFrame([{"order_id": "ORD1", "settlement_id": "GW1", "link_type": "sale"}],
                       columns=MATCH_COLUMNS)
REVIEW = pd.DataFrame([{"settlement_id": "GW2", "candidate_order_ids": "ORD2, ORD9",
                        "reason": "ambiguous"},
                       {"settlement_id": "BK5", "candidate_order_ids": "ORD5",
                        "reason": "unconfirmed"}], columns=REVIEW_COLUMNS)


def test_unmatched_sales_get_a_status():
    left = unmatched.find_unmatched_sales(SALES, MATCHES, REVIEW)
    assert dict(zip(left["order_id"], left["status"])) == {
        "ORD2": "in_review",
        "ORD3": "batch_exception",
        "ORD4": "no_settlement_found",
        "ORD5": "unconfirmed",
    }


def test_unmatched_settlements_get_a_status():
    settlements = make_settlements([
        {"settlement_id": "GW1", "channel": "gateway", "txn_type": "payment"},
        {"settlement_id": "GW2", "channel": "gateway", "txn_type": "payment"},
        {"settlement_id": "SWG1", "channel": "swiggy", "txn_type": "payout"},
        {"settlement_id": "GW3", "channel": "gateway", "txn_type": "refund"},
        {"settlement_id": "GW4", "channel": "gateway", "txn_type": "payment"},
    ])
    left = unmatched.find_unmatched_settlements(settlements, MATCHES, REVIEW)
    assert dict(zip(left["settlement_id"], left["status"])) == {
        "GW2": "in_review",
        "SWG1": "batch_exception",
        "GW3": "refund_no_reference",
        "GW4": "no_order_found",
    }
