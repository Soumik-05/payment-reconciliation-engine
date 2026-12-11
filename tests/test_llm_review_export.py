"""Tests for the review export (src/llm/review_export.py)."""

import json

import pandas as pd

from src.llm import review_export

PACKET = {
    "payment_count": 1, "order_count": 1,
    "payments": [{"id": "GW1", "channel": "gateway", "store": "STORE01", "paid_on": "2026-01-06",
                  "paid_rs": "240.00", "reason": "amount_differs"}],
    "orders": [{"id": "ORD0000001", "store": "STORE01", "ordered_on": "2026-01-05",
                "order_rs": "250.00"}],
    "pairs": [{"payment": "GW1", "order": "ORD0000001", "gap_rs": "-10.00", "paid": "less",
               "reference_matches": False, "store_matches": True}],
}

ROWS = pd.DataFrame([{
    "decision_id": "GW1", "evidence": json.dumps(PACKET),
    "model_explanation": "Paid ₹240.00 | order ₹250.00.",   # a | must not break the table
    "model_action": "raise_short_payment_claim", "rule_action": "raise_short_payment_claim",
    "model_claims": json.dumps({"reference_matches": False, "store_matches": True,
                                "amount_matches": False}),
    "guardrail_result": "passed", "model": "test-model",
}])


def test_one_table_row_per_explanation_with_blank_mark_column():
    text = review_export.review_markdown(ROWS, answered=48, sample_size=200)
    assert "**Model: test-model.** **Picked from 48 answered decisions** of the 200-decision" in text
    assert "(152 not answered)" in text
    header = next(line for line in text.splitlines() if line.startswith("| # |"))
    assert "Clear and correct? (yes/no)" in header
    row = next(line for line in text.splitlines() if line.startswith("| 1 |"))
    assert row.endswith("| passed<br>(reference no, store yes, amount no) |  |  |")   # marks left blank
    assert row.count(" | ") == header.count(" | ")       # the | in the text did not add a column


def test_evidence_is_shown_as_readable_lines():
    lines = review_export.evidence_lines(PACKET)
    assert lines[0] == "Payment GW1: ₹240.00 paid 2026-01-06, gateway, store STORE01; amount_differs"
    assert lines[2] == ("GW1 vs ORD0000001: gap ₹-10.00 (paid less), "
                        "reference matches no, store matches yes")
