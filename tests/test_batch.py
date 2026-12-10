"""Tests for pass 3 (src/matching/batch.py)."""

import pandas as pd

from src.matching import batch
from tests.factories import make_sales, make_settlements

# Two Swiggy orders in the week Monday 5 Jan - Sunday 11 Jan 2026: Rs 300 + Rs 200.
SALES = make_sales([
    {"order_id": "ORD0000001", "store_id": "STORE13", "order_ts": "2026-01-06 13:00",
     "amount": 300.00, "payment_method": "SWIGGY"},
    {"order_id": "ORD0000002", "store_id": "STORE13", "order_ts": "2026-01-09 20:00",
     "amount": 200.00, "payment_method": "SWIGGY"},
])


def payout(order_count, gross, fee, net):
    return make_settlements([{
        "settlement_id": "SWG1", "channel": "swiggy", "txn_type": "payout", "store_id": "STORE13",
        "period_start": "2026-01-05", "period_end": "2026-01-11", "settlement_ts": "2026-01-14",
        "order_count": order_count, "gross_amount": gross, "fee": fee, "net_amount": net,
    }])


def test_payout_that_agrees_with_pos_links_every_order():
    matches, exceptions = batch.check_batches(SALES, payout(2, 500.00, 130.00, 370.00))
    assert sorted(matches["order_id"]) == ["ORD0000001", "ORD0000002"]
    assert set(matches["settlement_id"]) == {"SWG1"}
    assert set(matches["match_pass"]) == {3}
    assert exceptions.empty


def test_over_count_is_flagged_and_nothing_is_linked():
    matches, exceptions = batch.check_batches(SALES, payout(3, 800.00, 208.00, 592.00))
    assert matches.empty
    assert exceptions.iloc[0]["flags"] == "over_count"
    assert exceptions.iloc[0]["order_count_diff"] == 1


def test_under_count_is_flagged():
    matches, exceptions = batch.check_batches(SALES, payout(1, 300.00, 78.00, 222.00))
    assert matches.empty
    assert exceptions.iloc[0]["flags"] == "under_count"


def test_same_count_different_gross_is_an_amount_gap():
    matches, exceptions = batch.check_batches(SALES, payout(2, 480.00, 124.80, 355.20))
    assert matches.empty
    assert exceptions.iloc[0]["flags"] == "amount_gap"
    assert exceptions.iloc[0]["gross_diff"] == -20.00


def test_week_with_no_payout_is_flagged():
    no_payouts = make_settlements([])
    matches, exceptions = batch.check_batches(SALES, no_payouts)
    assert matches.empty
    assert exceptions.iloc[0]["flags"] == "missing_payout"
    assert pd.isna(exceptions.iloc[0]["settlement_id"])


def test_refund_deduction_is_flagged_but_orders_still_link():
    # gross 500 - fee 110 - net 340 = Rs 50 of refunds deducted.
    matches, exceptions = batch.check_batches(SALES, payout(2, 500.00, 110.00, 340.00))
    assert len(matches) == 2
    assert exceptions.iloc[0]["flags"] == "refund"
    assert exceptions.iloc[0]["refund_deducted"] == 50.00
