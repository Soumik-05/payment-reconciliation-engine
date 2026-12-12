"""Tests for the held-out check of prompt v3: the held-out sample (src/llm/sample.py), the run's
settings (src/llm/holdout.py) and its review file (src/llm/review_export_v3_holdout.py)."""

import json

import pandas as pd

from src import config
from src.llm import sample
from tests.test_llm_sample import decisions

# An evaluation sample of 40 decisions in three groups.
EVALUATION_SAMPLE = decisions({
    ("1 quick confirm", "bank", "narration_truncated"): 20,
    ("2 pairing only", "gateway", "twin_pair"): 12,
    ("3 money question", "wallet", "amount_differs"): 8,
})
# The first 10 decisions were reviewed: 5 bank, 5 gateway.
REVIEWED = list(EVALUATION_SAMPLE["decision_id"].iloc[list(range(5)) + list(range(20, 25))])


def test_held_out_sample_never_picks_a_reviewed_decision():
    ids = sample.held_out_sample(EVALUATION_SAMPLE, REVIEWED, 10, seed=7)
    assert len(ids) == 10
    assert not set(ids) & set(REVIEWED)
    assert ids == sorted(ids)


def test_held_out_sample_has_the_mix_of_the_decisions_left():
    # Left after the review: 15 bank, 7 gateway, 8 wallet (30). Exact shares of 10 places:
    # 5.0, 2.33, 2.67. Whole parts 5+2+2 = 9; the place left goes to wallet (0.67).
    ids = sample.held_out_sample(EVALUATION_SAMPLE, REVIEWED, 10, seed=7)
    picked = EVALUATION_SAMPLE[EVALUATION_SAMPLE["decision_id"].isin(ids)]
    assert picked.groupby("channels").size().to_dict() == {"bank": 5, "gateway": 2, "wallet": 3}


def test_held_out_sample_is_the_same_for_the_same_seed():
    first = sample.held_out_sample(EVALUATION_SAMPLE, REVIEWED, 10, seed=7)
    again = sample.held_out_sample(EVALUATION_SAMPLE.iloc[::-1], REVIEWED, 10, seed=7)
    assert first == again                                   # input order must not matter


def test_held_out_run_writes_only_its_own_table_and_file():
    from src.llm import holdout
    from src.llm.review_rerun import TABLES
    assert holdout.PROMPT_VERSION == "v3"
    assert holdout.TABLE == "ai_explanations_v3_holdout"
    assert holdout.TABLE not in TABLES.values()               # v1, v2 and v3 tables stay as they are
    assert holdout.SQL_FILE == "17_create_ai_explanations_v3_holdout.sql"
    assert config.AI_EXPLANATIONS_V3_HOLDOUT_CSV not in (
        config.AI_EXPLANATIONS_CSV, config.AI_EXPLANATIONS_V2_CSV, config.AI_EXPLANATIONS_V3_CSV)
    assert (config.LLM_HOLDOUT_SIZE, config.LLM_HOLDOUT_SEED) == (20, 7)
    assert config.LLM_HOLDOUT_SEED != config.LLM_SEED          # not the seed that picked the review


PACKET = {
    "payment_count": 1, "order_count": 1,
    "payments": [{"id": "WL1", "channel": "wallet", "store": "STORE02", "paid_on": "2026-01-06",
                  "paid_rs": "240.00", "reason": "amount_differs"}],
    "orders": [{"id": "ORD0000002", "store": "STORE02", "ordered_on": "2026-01-05",
                "order_rs": "250.00"}],
    "pairs": [{"payment": "WL1", "order": "ORD0000002", "gap_rs": "-10.00", "paid": "less",
               "reference_matches": False, "store_matches": True}],
}
CLAIMS = json.dumps({"reference_matches": False, "store_matches": True, "amount_matches": False})
ROWS = pd.DataFrame([
    {"decision_id": "WL2", "evidence": json.dumps(PACKET),
     "model_explanation": "The store matches the narration.", "model_action": "check_overpayment",
     "rule_action": "raise_short_payment_claim", "model_claims": CLAIMS,
     "guardrail_result": "wrong_channel_vocabulary", "rejected_items": "narration (channel: wallet)",
     "model": "test-model"},
    {"decision_id": "WL1", "evidence": json.dumps(PACKET),
     "model_explanation": "Paid ₹240.00 | ₹10.00 less than the ₹250.00 order.",
     "model_action": "raise_short_payment_claim", "rule_action": "raise_short_payment_claim",
     "model_claims": CLAIMS, "guardrail_result": "passed", "rejected_items": None,
     "model": "test-model"},
])


def test_held_out_review_file_has_one_v3_row_per_decision_with_blank_marks():
    from src.llm.review_export_v3_holdout import review_markdown_v3_holdout
    text = review_markdown_v3_holdout(ROWS, left_out=20)
    assert "**Model: test-model. Prompt version: v3.** 2 decisions that were not used" in text
    assert "seed 7" in text and "leaving out the 20 decisions of the earlier reviews" in text
    header = next(line for line in text.splitlines() if line.startswith("| # |"))
    assert header == ("| # | Decision | Evidence | v3 explanation | v3 suggested action | Rule action "
                      "| v3 guardrail (model's claims) | Clear and correct? (yes/no) | Notes |")
    first = next(line for line in text.splitlines() if line.startswith("| 1 |"))
    second = next(line for line in text.splitlines() if line.startswith("| 2 |"))
    assert first.startswith("| 1 | WL1 | Payment WL1: ₹240.00 paid 2026-01-06, wallet")   # sorted by id
    assert "| passed<br>(reference no, store yes, amount no) |  |  |" in first       # marks blank
    assert first.count(" | ") == header.count(" | ")      # the | in the text did not add a column
    assert "| wrong_channel_vocabulary: narration (channel: wallet)<br>" in second
