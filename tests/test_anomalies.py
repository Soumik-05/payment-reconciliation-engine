"""Tests for src/matching/anomalies.py."""

import pandas as pd

from src.matching import anomalies
from src.matching.schema import (BATCH_COLUMNS, CASH_COLUMNS, MATCH_COLUMNS,
                                 UNMATCHED_SALES_COLUMNS, UNMATCHED_SETTLEMENT_COLUMNS)


def link(settlement_id, link_type, channel="gateway", order=100.00, settled=100.00, delay=1):
    diff = round(settled - order, 2) if link_type in ("sale", "duplicate") else None
    return {"order_id": "ORD_" + settlement_id, "settlement_id": settlement_id, "channel": channel,
            "store_id": "STORE01", "link_type": link_type, "match_pass": 1, "confidence": 1.0,
            "order_amount": order, "settled_amount": settled, "amount_diff": diff,
            "delay_days": delay}


def empty(columns):
    return pd.DataFrame(columns=columns)


def reasons(found):
    return dict(zip(found["settlement_id"], found["reason_code"]))


def test_linked_rows_get_the_right_reason_codes():
    matches = pd.DataFrame([
        link("OK", "sale"),
        link("ROUND", "sale", settled=99.99),            # 1 paisa: rounding, not a problem
        link("SHORT", "sale", settled=75.00),
        link("OVER", "sale", settled=110.00),
        link("LATE", "sale", channel="wallet", delay=4),  # wallet promises T+2
        link("DUP", "duplicate"),
        link("REF", "refund", settled=-40.00, delay=None),
        link("CB", "chargeback", settled=-100.00, delay=None),
    ], columns=MATCH_COLUMNS)
    found = anomalies.find_anomalies(matches, empty(UNMATCHED_SALES_COLUMNS),
                                     empty(UNMATCHED_SETTLEMENT_COLUMNS),
                                     empty(BATCH_COLUMNS), empty(CASH_COLUMNS))
    assert reasons(found) == {"SHORT": "short_paid", "OVER": "over_paid", "LATE": "delayed",
                              "DUP": "duplicate", "REF": "refund", "CB": "chargeback"}


def test_refund_is_never_reported_as_short_paid():
    matches = pd.DataFrame([link("REF", "refund", settled=-40.00, delay=None)], columns=MATCH_COLUMNS)
    found = anomalies.find_anomalies(matches, empty(UNMATCHED_SALES_COLUMNS),
                                     empty(UNMATCHED_SETTLEMENT_COLUMNS),
                                     empty(BATCH_COLUMNS), empty(CASH_COLUMNS))
    assert found["reason_code"].tolist() == ["refund"]


def test_unmatched_batch_and_cash_problems_get_reason_codes():
    unmatched_sales = pd.DataFrame([
        {"order_id": "ORD1", "store_id": "STORE01", "amount": 100.0, "payment_method": "UPI",
         "status": "no_settlement_found"},
        {"order_id": "ORD2", "store_id": "STORE01", "amount": 100.0, "payment_method": "CARD",
         "status": "in_review"},                                         # pending, not missing
        {"order_id": "ORD3", "store_id": "STORE01", "amount": 100.0, "payment_method": "WALLET",
         "status": "unconfirmed"},                                       # possible, not missing
    ], columns=UNMATCHED_SALES_COLUMNS)
    unmatched_settlements = pd.DataFrame([
        {"settlement_id": "GW9", "channel": "gateway", "store_id": "STORE01", "txn_type": "refund",
         "gross_amount": -50.0, "status": "refund_no_reference"},
    ], columns=UNMATCHED_SETTLEMENT_COLUMNS)
    batch_exceptions = pd.DataFrame([
        {"settlement_id": "SWG1", "channel": "swiggy", "store_id": "STORE13", "payout_orders": 21,
         "pos_orders": 20, "gross_diff": 300.0, "pos_gross": 5000.0, "refund_deducted": 80.0,
         "flags": "over_count,refund"},
    ], columns=BATCH_COLUMNS)
    cash_results = pd.DataFrame([
        {"settlement_id": "DS1", "store_id": "STORE01", "pos_cash": 500.0, "deposited": 480.0,
         "difference": -20.0, "status": "short"},
        {"settlement_id": "DS2", "store_id": "STORE01", "pos_cash": 300.0, "deposited": 300.0,
         "difference": 0.0, "status": "ok"},
    ], columns=CASH_COLUMNS)

    found = anomalies.find_anomalies(empty(MATCH_COLUMNS), unmatched_sales, unmatched_settlements,
                                     batch_exceptions, cash_results)
    codes = sorted(zip(found["reason_code"], found["order_id"].fillna(found["settlement_id"])))
    assert codes == [("cash_short", "DS1"), ("duplicate", "SWG1"), ("missing", "ORD1"),
                     ("refund", "GW9"), ("refund", "SWG1"), ("unconfirmed", "ORD3")]
    missing = found[found["reason_code"] == "missing"].iloc[0]
    assert missing["channel"] == "gateway/bank"   # a UPI order could have gone either way
