"""Tests for the metric functions in src/evaluation/evaluate.py."""

import pandas as pd
import pytest

from src.evaluation import evaluate


def pairs(rows):
    return pd.DataFrame(rows, columns=["order_id", "settlement_id"])


def test_link_metrics_counts_right_wrong_and_missed_links():
    predicted = pairs([("ORD1", "S1"), ("ORD2", "S9")])               # one right, one wrong
    truth = pairs([("ORD1", "S1"), ("ORD2", "S2"), ("ORD3", "S3")])
    result = evaluate.link_metrics(predicted, truth)
    assert result["correct_links"] == 1
    assert result["false_links"] == 1
    assert result["missed_links"] == 2
    assert result["precision"] == pytest.approx(0.5)
    assert result["recall"] == pytest.approx(1 / 3)


def test_true_links_skips_missing_orders_and_repeats():
    labels = pd.DataFrame({
        "order_id": ["ORD1", "ORD1", "ORD2"],
        "settlement_row_id": ["SWG1", "SWG1", ""],   # a duplicate inside a payout; a missing order
    })
    assert evaluate.true_links(labels).values.tolist() == [["ORD1", "SWG1"]]


def test_unconfirmed_check_sorts_flagged_orders_by_what_they_really_are():
    labels = pd.DataFrame({
        "order_id": ["ORD1", "ORD2", "ORD3"],
        "settlement_row_id": ["", "BK2", "BK3"],
        "issue_type": ["missing_settlement", "narration_truncated", "amount_mismatch"],
    })
    review_queue = pd.DataFrame({
        "settlement_id": ["BK2", "BK9"],
        "candidate_order_ids": ["ORD1, ORD2", "ORD3"],    # ORD3's real row BK3 was not offered
        "reason": ["unconfirmed", "unconfirmed"],
    })
    result = evaluate.unconfirmed_check(labels, review_queue).iloc[0]
    assert result["unconfirmed_orders"] == 3
    assert result["truly_missing"] == 1
    assert result["true_row_in_candidates"] == 1
    assert result["paid_through_other_row"] == 1


def test_summary_shares_splits_platform_payouts_from_other_channels():
    by_channel = pd.DataFrame({
        "channel": ["payout_swiggy", "payout_zomato", "settlement_gateway"],
        "true_links": [10, 10, 20],
        "correct_links": [4, 6, 18],
        "missed_links": [6, 4, 2],              # 10 of the 12 missed links are platform orders
    })
    unconfirmed = pd.DataFrame({"unconfirmed_orders": [4], "true_row_in_candidates": [3]})
    result = evaluate.summary_shares(by_channel, unconfirmed).set_index("measure")["share"]
    assert result["missed links in platform payouts"] == pytest.approx(10 / 12)
    assert result["recall without platform payouts"] == pytest.approx(18 / 20)
    assert result["unconfirmed with true row offered"] == pytest.approx(3 / 4)
