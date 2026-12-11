"""Test that src/matching/pipeline.py runs the passes in order (no database involved)."""

from src.matching import pipeline
from tests.factories import make_sales, make_settlements


def test_passes_run_in_order_and_ambiguous_pair_is_not_matched():
    sales = make_sales([
        # Matched in pass 1 by reference.
        {"order_id": "ORD0000001", "store_id": "STORE01", "order_ts": "2026-01-05 09:00",
         "amount": 500.00, "payment_method": "CARD"},
        # A same-amount, same-store, same-day pair with no references: must go to review.
        {"order_id": "ORD0000002", "store_id": "STORE01", "order_ts": "2026-01-05 10:00",
         "amount": 1000.00, "payment_method": "CARD"},
        {"order_id": "ORD0000003", "store_id": "STORE01", "order_ts": "2026-01-05 10:30",
         "amount": 1000.00, "payment_method": "CARD"},
    ])
    gateway = {"channel": "gateway", "txn_type": "payment", "store_id": "STORE01",
               "settlement_ts": "2026-01-06"}
    settlements = make_settlements([
        {**gateway, "settlement_id": "GW1", "reference": "ORD0000001",
         "gross_amount": 500.00, "net_amount": 489.38},
        {**gateway, "settlement_id": "GW2", "gross_amount": 1000.00, "net_amount": 978.76},
        {**gateway, "settlement_id": "GW3", "gross_amount": 1000.00, "net_amount": 978.76},
    ])

    results = pipeline.run_matching(sales, settlements)

    assert results["matches"][["order_id", "settlement_id", "match_pass"]].values.tolist() == [
        ["ORD0000001", "GW1", 1]]
    assert sorted(results["review_queue"]["settlement_id"]) == ["GW2", "GW3"]
    statuses = dict(zip(results["unmatched_sales"]["order_id"], results["unmatched_sales"]["status"]))
    assert statuses == {"ORD0000002": "in_review", "ORD0000003": "in_review"}
    # Orders waiting for review are not reported as missing.
    assert "missing" not in set(results["anomalies"]["reason_code"])


def test_missing_only_when_no_candidate_exists_otherwise_unconfirmed():
    sales = make_sales([
        # Paid 10% short, no reference: a possible settlement exists -> unconfirmed.
        {"order_id": "ORD0000001", "store_id": "STORE01", "order_ts": "2026-01-05 10:00",
         "amount": 1000.00, "payment_method": "CARD"},
        # Bank narration cut off before the store: a possible settlement exists -> unconfirmed.
        {"order_id": "ORD0000002", "store_id": "STORE02", "order_ts": "2026-01-05 11:00",
         "amount": 250.00, "payment_method": "UPI"},
        # Nothing in any channel could be its payment -> missing.
        {"order_id": "ORD0000003", "store_id": "STORE01", "order_ts": "2026-01-05 12:00",
         "amount": 400.00, "payment_method": "WALLET"},
    ])
    settlements = make_settlements([
        {"settlement_id": "GW1", "channel": "gateway", "txn_type": "payment", "store_id": "STORE01",
         "settlement_ts": "2026-01-06", "gross_amount": 900.00, "net_amount": 880.88},
        {"settlement_id": "BK1", "channel": "bank", "txn_type": "payment",
         "settlement_ts": "2026-01-05", "gross_amount": 250.00, "net_amount": 250.00,
         "narration": "UPI/123456789012/S"},
    ])

    results = pipeline.run_matching(sales, settlements)

    assert results["matches"].empty                       # nothing is proven, so nothing is matched
    review = results["review_queue"]
    assert review[["settlement_id", "candidate_order_ids", "reason", "sub_reason"]].values.tolist() == [
        ["BK1", "ORD0000002", "unconfirmed", "narration_truncated"],
        ["GW1", "ORD0000001", "unconfirmed", "amount_differs"]]
    statuses = dict(zip(results["unmatched_sales"]["order_id"], results["unmatched_sales"]["status"]))
    assert statuses == {"ORD0000001": "unconfirmed", "ORD0000002": "unconfirmed",
                        "ORD0000003": "no_settlement_found"}
    codes = dict(zip(results["anomalies"]["order_id"], results["anomalies"]["reason_code"]))
    assert codes == {"ORD0000001": "unconfirmed", "ORD0000002": "unconfirmed",
                     "ORD0000003": "missing"}
