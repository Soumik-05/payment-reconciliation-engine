"""Tests for the stratified sample (src/llm/sample.py)."""

import pandas as pd

from src.llm import sample


def decisions(groups):
    """groups: {(tier, channels, review_reasons): how many decisions}."""
    rows = []
    for (tier, channels, reasons), count in groups.items():
        for i in range(count):
            rows.append({"decision_id": f"{channels[:2].upper()}{tier[0]}{reasons[:3]}{i:03d}",
                         "tier": tier, "channels": channels, "review_reasons": reasons})
    return pd.DataFrame(rows)


QUEUE = decisions({
    ("1 quick confirm", "bank", "narration_truncated"): 50,
    ("2 pairing only", "gateway", "twin_pair"): 30,
    ("3 money question", "wallet", "amount_differs"): 15,
    ("3 money question", "bank/gateway", "amount_differs, narration_truncated"): 5,
})


def test_allocation_is_proportional_and_adds_up_exactly():
    # Exact shares of 7 places: 3.5, 2.1, 1.05, 0.35. Whole parts 3+2+1+0 = 6; the one place
    # left goes to the largest fraction (0.5).
    taken = sample.allocate({"a": 50, "b": 30, "c": 15, "d": 5}, 7)
    assert taken == {"a": 4, "b": 2, "c": 1, "d": 0}
    assert sum(sample.allocate({"a": 518, "b": 206, "c": 100, "d": 5}, 200).values()) == 200


def test_sample_has_the_same_mix_as_the_queue():
    chosen = sample.stratified_sample(QUEUE, 20, seed=42)
    counts = chosen[chosen["in_sample"]].groupby("stratum").size().to_dict()
    assert counts == {
        "1 quick confirm | bank | narration_truncated": 10,
        "2 pairing only | gateway | twin_pair": 6,
        "3 money question | wallet | amount_differs": 3,
        "3 money question | bank/gateway | amount_differs, narration_truncated": 1,
    }


def test_sample_takes_the_first_decisions_in_the_fixed_random_order():
    # These are the decisions the explainer asks the model about first, so a sample drawn this
    # way is already answered in the cache.
    chosen = sample.stratified_sample(QUEUE, 20, seed=42)
    order = sample.random_order(QUEUE["decision_id"], seed=42)
    group = "2 pairing only | gateway | twin_pair"
    ids_in_group = set(chosen.loc[chosen["stratum"] == group, "decision_id"])
    first_six = [d for d in order if d in ids_in_group][:6]
    assert set(chosen.loc[chosen["in_sample"] & (chosen["stratum"] == group), "decision_id"]) == set(first_six)


def test_same_seed_same_sample():
    first = sample.stratified_sample(QUEUE, 20, seed=42)
    second = sample.stratified_sample(QUEUE.iloc[::-1], 20, seed=42)   # input order must not matter
    assert set(first.loc[first["in_sample"], "decision_id"]) == set(second.loc[second["in_sample"], "decision_id"])
