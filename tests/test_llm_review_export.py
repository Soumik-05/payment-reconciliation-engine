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


# --- v2 review file ---------------------------------------------------------------------------

def test_reviewed_decision_ids_are_read_from_the_table_in_order():
    from src.llm.review_rerun import reviewed_decision_ids
    text = ("# Review\n\n| # | Decision | Evidence |\n|---|---|---|\n"
            "| 1 | GW000005134 | x |\n| 2 | WLT000005877 | y |\nNot a row | 3 | S1 |\n")
    assert reviewed_decision_ids(text) == ["GW000005134", "WLT000005877"]


def test_v2_review_file_shows_v1_next_to_v2_with_blank_marks():
    from src.llm.review_export_v2 import review_markdown_v2
    v1 = ROWS.assign(model_explanation="v1 text: it is confirmed.")
    v2 = ROWS.assign(model_explanation="v2 text: check the store first.", rejected_items=None)
    text = review_markdown_v2(["GW1"], v1, v2)
    assert "Prompt version: v2." in text
    header = next(line for line in text.splitlines() if line.startswith("| # |"))
    assert "| v1 explanation | v2 explanation |" in header
    row = next(line for line in text.splitlines() if line.startswith("| 1 |"))
    assert "| v1 text: it is confirmed. | v2 text: check the store first. |" in row
    assert row.endswith("|  |  |")                                    # marks left blank
    assert row.count(" | ") == header.count(" | ")


def test_v2_review_file_shows_what_the_guardrail_rejected():
    from src.llm.review_export_v2 import review_markdown_v2
    v2 = ROWS.assign(guardrail_result="overconfident_wording", rejected_items="confirmed")
    row = next(line for line in review_markdown_v2(["GW1"], ROWS, v2).splitlines()
               if line.startswith("| 1 |"))
    assert "| overconfident_wording: confirmed<br>(reference no, store yes, amount no) |" in row


# --- v3 re-run and review file -------------------------------------------------------------------

def test_each_re_run_writes_only_its_own_table_and_file():
    from src import config
    from src.llm.review_rerun import RERUNS
    assert RERUNS["v2"]["table"] == "ai_explanations_v2"
    assert RERUNS["v3"]["table"] == "ai_explanations_v3"
    assert RERUNS["v3"]["sql"] == "16_create_ai_explanations_v3.sql"
    assert RERUNS["v3"]["csv"] == config.AI_EXPLANATIONS_V3_CSV
    assert RERUNS["v3"]["compare_with"] == ["v1", "v2"]          # compared with, never written
    assert "ai_explanations" not in [run["table"] for run in RERUNS.values()]   # v1 is never re-run


def test_decision_table_shows_every_version_and_the_newest_tokens():
    from src.llm.review_rerun import decision_table
    v2 = ROWS.assign(model_action="check_overpayment", prompt_tokens=800, completion_tokens=150,
                     rejected_items=None, from_cache=False)
    v3 = v2.assign(guardrail_result="no_evidence_amount", rejected_items="none of ₹240.00",
                   prompt_tokens=900, completion_tokens=100)
    table = decision_table({"v1": ROWS, "v2": v2, "v3": v3})
    row = table.iloc[0]
    assert (row["action_v1"], row["action_v2"], row["action_v3"]) == (
        "raise_short_payment_claim", "check_overpayment", "check_overpayment")
    assert row["guardrail_v3"] == "no_evidence_amount"
    assert row["rejected_items_v3"] == "none of ₹240.00"
    assert row["total_tokens_v3"] == 1000
    assert "total_tokens_v2" not in table.columns                 # only the newest version's tokens


def test_v3_review_file_shows_v2_next_to_v3_with_blank_marks():
    from src.llm.review_export_v3 import review_markdown_v3
    v2 = ROWS.assign(model_explanation="v2 text: check the store first.", rejected_items=None)
    v3 = ROWS.assign(model_explanation="v3 text: paid ₹240.00, ₹10.00 less than ₹250.00.",
                     rejected_items=None)
    text = review_markdown_v3(["GW1"], v2, v3)
    assert "Prompt version: v3." in text
    header = next(line for line in text.splitlines() if line.startswith("| # |"))
    assert "| v2 explanation | v3 explanation | v3 suggested action |" in header
    row = next(line for line in text.splitlines() if line.startswith("| 1 |"))
    assert "| v2 text: check the store first. | v3 text: paid ₹240.00, ₹10.00 less than ₹250.00. |" in row
    assert row.endswith("|  |  |")                                    # marks left blank
    assert row.count(" | ") == header.count(" | ")
