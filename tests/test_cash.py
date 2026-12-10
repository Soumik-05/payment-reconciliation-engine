"""Tests for pass 4 (src/matching/cash.py)."""

from src.matching import cash
from tests.factories import make_sales, make_settlements

# Two cash orders at STORE01 on 5 Jan 2026: Rs 100.00 + Rs 250.50 = Rs 350.50.
SALES = make_sales([
    {"order_id": "ORD0000001", "store_id": "STORE01", "order_ts": "2026-01-05 10:00",
     "amount": 100.00, "payment_method": "CASH"},
    {"order_id": "ORD0000002", "store_id": "STORE01", "order_ts": "2026-01-05 18:00",
     "amount": 250.50, "payment_method": "CASH"},
])


def deposit(amount):
    return make_settlements([{
        "settlement_id": "DS1", "channel": "cash", "txn_type": "deposit", "store_id": "STORE01",
        "period_start": "2026-01-05", "period_end": "2026-01-05", "settlement_ts": "2026-01-06",
        "gross_amount": amount, "net_amount": amount,
    }])


def test_deposit_that_agrees_links_all_cash_orders():
    matches, days = cash.check_cash(SALES, deposit(350.50))
    assert days.iloc[0]["status"] == "ok"
    assert sorted(matches["order_id"]) == ["ORD0000001", "ORD0000002"]
    assert set(matches["confidence"]) == {0.90}
    assert set(matches["delay_days"]) == {1}


def test_short_deposit_is_flagged():
    matches, days = cash.check_cash(SALES, deposit(340.50))
    assert days.iloc[0]["status"] == "short"
    assert days.iloc[0]["difference"] == -10.00
    assert set(matches["confidence"]) == {0.70}   # still linked, but less sure


def test_small_coin_difference_is_within_tolerance():
    _, days = cash.check_cash(SALES, deposit(350.00))   # 50 paise short
    assert days.iloc[0]["status"] == "ok"


def test_day_with_no_deposit_is_flagged():
    matches, days = cash.check_cash(SALES, make_settlements([]))
    assert matches.empty
    assert days.iloc[0]["status"] == "no_deposit"
    assert days.iloc[0]["pos_cash"] == 350.50
