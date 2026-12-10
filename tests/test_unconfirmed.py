"""Tests for the unconfirmed check (src/matching/unconfirmed.py)."""

from src.matching import unconfirmed
from tests.factories import make_sales, make_settlements


def upi_order(order_id="ORD0000001", store="STORE01", amount=250.00):
    return {"order_id": order_id, "store_id": store, "order_ts": "2026-01-05 10:00",
            "amount": amount, "payment_method": "UPI"}


def bank_row(settlement_id, narration, amount=250.00, day="2026-01-05"):
    return {"settlement_id": settlement_id, "channel": "bank", "txn_type": "payment",
            "gross_amount": amount, "net_amount": amount, "settlement_ts": day,
            "narration": narration}


def gateway_row(settlement_id, gross, net, store="STORE01", day="2026-01-06"):
    return {"settlement_id": settlement_id, "channel": "gateway", "txn_type": "payment",
            "store_id": store, "gross_amount": gross, "net_amount": net, "settlement_ts": day}


def test_no_plausible_row_anywhere_means_no_review_row():
    # Every row fails at least one test, so the order stays truly missing.
    sales = make_sales([upi_order()])
    settlements = make_settlements([
        gateway_row("GW_STORE", 250.00, 248.82, store="STORE02"),      # another store
        gateway_row("GW_LATE", 250.00, 248.82, day="2026-01-20"),       # outside the window
        gateway_row("GW_FAR", 400.00, 398.11),                          # 60% off: not plausible
        bank_row("BK_AMOUNT", "UPI/123456789012/S", amount=251.00),     # no store, amount off
    ])
    review = unconfirmed.find_unconfirmed(sales, settlements)
    assert review.empty


def test_cut_off_narration_with_fitting_amount_is_unconfirmed():
    # The bank narration lost the store and the order id, but amount and date fit.
    sales = make_sales([upi_order()])
    settlements = make_settlements([bank_row("BK1", "UPI/123456789012/S")])
    review = unconfirmed.find_unconfirmed(sales, settlements)

    assert review[["settlement_id", "candidate_order_ids", "reason"]].values.tolist() == [
        ["BK1", "ORD0000001", "unconfirmed"]]
    assert review.iloc[0]["detail"] == unconfirmed.STORE_NOT_READABLE


def test_amount_mismatch_without_reference_is_unconfirmed():
    # Same store, inside the window, no reference, paid 10% short: possible, not proven.
    sales = make_sales([upi_order(amount=1000.00)])
    settlements = make_settlements([gateway_row("GW1", 900.00, 895.75)])
    review = unconfirmed.find_unconfirmed(sales, settlements)

    assert review[["settlement_id", "candidate_order_ids", "candidate_count"]].values.tolist() == [
        ["GW1", "ORD0000001", 1]]
    assert review.iloc[0]["detail"] == unconfirmed.AMOUNT_DIFFERS


def test_every_plausible_order_is_listed_on_the_row():
    # A cut-off narration fits two orders from different stores: both are listed for review.
    sales = make_sales([upi_order("ORD0000001", "STORE01"), upi_order("ORD0000002", "STORE07")])
    settlements = make_settlements([bank_row("BK1", "UPI/123456789012/ST")])
    review = unconfirmed.find_unconfirmed(sales, settlements)
    assert review["candidate_order_ids"].tolist() == ["ORD0000001, ORD0000002"]
    assert review["candidate_count"].tolist() == [2]
