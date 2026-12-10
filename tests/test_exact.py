"""Tests for pass 1 (src/matching/exact.py)."""

import pandas as pd

from src.matching import exact
from tests.factories import make_sales, make_settlements

SALES = make_sales([
    {"order_id": "ORD0000001", "store_id": "STORE01", "order_ts": "2026-01-05 10:00",
     "amount": 500.00, "payment_method": "CARD"},
    {"order_id": "ORD0000002", "store_id": "STORE02", "order_ts": "2026-01-05 11:00",
     "amount": 250.00, "payment_method": "UPI"},
    {"order_id": "ORD0000003", "store_id": "STORE01", "order_ts": "2026-01-05 12:00",
     "amount": 90.00, "payment_method": "CASH"},
])


def gateway_row(settlement_id, reference, gross, txn_type="payment", day="2026-01-06"):
    return {"settlement_id": settlement_id, "channel": "gateway", "txn_type": txn_type,
            "store_id": "STORE01", "reference": reference, "gross_amount": gross,
            "settlement_ts": day}


def test_reference_and_amount_match_exactly():
    settlements = make_settlements([gateway_row("GW1", "ORD0000001", 500.00)])
    matches = exact.match_exact(SALES, settlements)
    assert len(matches) == 1
    match = matches.iloc[0]
    assert (match["order_id"], match["settlement_id"], match["link_type"]) == ("ORD0000001", "GW1", "sale")
    assert match["match_pass"] == 1
    assert match["confidence"] == 1.00
    assert match["delay_days"] == 1


def test_bank_narration_must_end_with_a_clean_order_id():
    settlements = make_settlements([
        {"settlement_id": "S1", "channel": "bank", "txn_type": "payment", "gross_amount": 250.00,
         "narration": "UPI/123456789012/STORE02/ORD0000002", "settlement_ts": "2026-01-05"},
        {"settlement_id": "S2", "channel": "bank", "txn_type": "payment", "gross_amount": 250.00,
         "narration": "UPI/123456789012/STORE02/ORD00", "settlement_ts": "2026-01-05"},  # truncated
    ])
    matches = exact.match_exact(SALES, settlements)
    assert matches["settlement_id"].tolist() == ["S1"]


def test_second_settlement_of_the_same_order_is_a_duplicate():
    settlements = make_settlements([
        gateway_row("GW1", "ORD0000001", 500.00),
        gateway_row("GW2", "ORD0000001", 500.00),
    ])
    matches = exact.match_exact(SALES, settlements)
    assert dict(zip(matches["settlement_id"], matches["link_type"])) == {"GW1": "sale", "GW2": "duplicate"}


def test_refund_and_chargeback_are_their_own_link_types():
    settlements = make_settlements([
        gateway_row("GW1", "ORD0000001", 500.00),
        gateway_row("GW2", "ORD0000001", -200.00, txn_type="refund", day="2026-01-12"),
        gateway_row("GW3", "ORD0000001", -500.00, txn_type="chargeback", day="2026-02-01"),
    ])
    matches = exact.match_exact(SALES, settlements).set_index("settlement_id")
    assert matches.loc["GW2", "link_type"] == "refund"
    assert matches.loc["GW3", "link_type"] == "chargeback"
    # Not compared as an amount mismatch.
    assert pd.isna(matches.loc["GW2", "amount_diff"])


def test_amount_differences_lower_the_confidence():
    settlements = make_settlements([gateway_row("GW1", "ORD0000001", 499.99)])   # 1 paisa: rounding
    rounding = exact.match_exact(SALES, settlements).iloc[0]
    assert rounding["confidence"] == 0.99
    assert rounding["amount_diff"] == -0.01

    settlements = make_settlements([gateway_row("GW1", "ORD0000001", 475.00)])   # short paid
    short = exact.match_exact(SALES, settlements).iloc[0]
    assert short["confidence"] == 0.95
    assert short["amount_diff"] == -25.00


def test_reference_to_an_order_paid_another_way_is_ignored():
    # ORD0000003 was paid in cash, so a gateway row pointing at it cannot be its settlement.
    settlements = make_settlements([gateway_row("GW1", "ORD0000003", 90.00)])
    assert exact.match_exact(SALES, settlements).empty
