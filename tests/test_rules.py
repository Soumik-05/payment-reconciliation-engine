"""Tests for pass 2 (src/matching/rules.py)."""

import pandas as pd
import pytest

from src.matching import rules
from tests.factories import make_sales, make_settlements

# A CARD order of Rs 1000 through the gateway: fee 18.00 + GST 3.24 -> net 978.76.
CARD_NET = 978.76


def gateway_row(settlement_id, net, store="STORE01", day="2026-01-06"):
    return {"settlement_id": settlement_id, "channel": "gateway", "txn_type": "payment",
            "store_id": store, "gross_amount": 1000.00, "net_amount": net, "settlement_ts": day}


def card_order(order_id, time="2026-01-05 10:00", store="STORE01"):
    return {"order_id": order_id, "store_id": store, "order_ts": time,
            "amount": 1000.00, "payment_method": "CARD"}


def test_expected_net_deducts_fee_and_gst_on_fee():
    net = rules.expected_net(pd.Series([1000.00]), pd.Series([0.018]))
    assert net.tolist() == pytest.approx([CARD_NET])


def test_single_candidate_is_matched():
    sales = make_sales([card_order("ORD0000001")])
    settlements = make_settlements([gateway_row("GW1", CARD_NET)])
    matches, review = rules.match_rules(sales, settlements)
    assert matches[["order_id", "settlement_id"]].values.tolist() == [["ORD0000001", "GW1"]]
    assert matches.iloc[0]["match_pass"] == 2
    assert review.empty


def test_same_amount_same_store_same_day_pair_goes_to_review():
    # Two orders minutes apart with identical amounts, and two settlements with no reference.
    sales = make_sales([card_order("ORD0000001", "2026-01-05 10:00"),
                        card_order("ORD0000002", "2026-01-05 10:20")])
    settlements = make_settlements([gateway_row("GW1", CARD_NET), gateway_row("GW2", CARD_NET)])
    matches, review = rules.match_rules(sales, settlements)

    assert matches.empty                                   # nothing auto-matched
    assert sorted(review["settlement_id"]) == ["GW1", "GW2"]
    assert set(review["reason"]) == {"ambiguous"}
    assert set(review["candidate_order_ids"]) == {"ORD0000001, ORD0000002"}
    assert set(review["candidate_count"]) == {2}
    assert set(review["sub_reason"]) == {"twin_pair"}


def test_one_order_fitting_two_payments_is_a_possible_duplicate():
    # One order, but two settlement rows with no reference both fit it: one may be a duplicate.
    sales = make_sales([card_order("ORD0000001")])
    settlements = make_settlements([gateway_row("GW1", CARD_NET), gateway_row("GW2", CARD_NET)])
    matches, review = rules.match_rules(sales, settlements)

    assert matches.empty
    assert review[["settlement_id", "candidate_order_ids", "sub_reason"]].values.tolist() == [
        ["GW1", "ORD0000001", "possible_duplicate"], ["GW2", "ORD0000001", "possible_duplicate"]]
    assert set(review["reason"]) == {"ambiguous"}


def test_no_match_outside_window_tolerance_or_store():
    sales = make_sales([card_order("ORD0000001")])
    settlements = make_settlements([
        gateway_row("GW_LATE", CARD_NET, day="2026-01-20"),           # 15 days: outside window
        gateway_row("GW_AMOUNT", CARD_NET - 1.00),                    # Rs 1 off: outside tolerance
        gateway_row("GW_STORE", CARD_NET, store="STORE02"),           # another store
    ])
    matches, review = rules.match_rules(sales, settlements)
    assert matches.empty
    assert review.empty


def test_bank_store_is_read_from_the_narration():
    sales = make_sales([{"order_id": "ORD0000001", "store_id": "STORE01",
                         "order_ts": "2026-01-05 10:00", "amount": 250.00, "payment_method": "UPI"}])
    settlements = make_settlements([
        # Order id misspelled ("0RD"), but the store is readable: matched on store/amount/date.
        {"settlement_id": "S1", "channel": "bank", "txn_type": "payment", "gross_amount": 250.00,
         "net_amount": 250.00, "settlement_ts": "2026-01-05",
         "narration": "UPI/123456789012/STORE01/0RD0000001"},
        # Truncated before the store: no store, so never a candidate.
        {"settlement_id": "S2", "channel": "bank", "txn_type": "payment", "gross_amount": 250.00,
         "net_amount": 250.00, "settlement_ts": "2026-01-05", "narration": "UPI/123456789012/S"},
    ])
    matches, review = rules.match_rules(sales, settlements)
    assert matches["settlement_id"].tolist() == ["S1"]
    assert review.empty
