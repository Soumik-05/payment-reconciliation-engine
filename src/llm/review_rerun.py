"""
review_rerun.py - entry point: asks the model again, with prompt v2, about the decisions a
person reviewed in docs/ai_explanation_review.md (prompt v1), and compares the two versions.

Run:  python -m src.llm.review_rerun

Only those decisions are sent to the model (20), not all 1,047. Version 1 is never changed:
the table ai_explanations, data/ai/ai_explanations.csv, the marked review file and the v1
evaluation files stay as they are, and v1's cached answers stay valid because the v1 prompt
text is never edited. The v2 answers go to:
  - table ai_explanations_v2 (sql/15), with prompt_version = v2;
  - data/ai/ai_explanations_v2.csv, a committed copy (the database is not committed);
  - data/processed/llm_evaluation_v2_comparison.csv and llm_evaluation_v2_decisions.csv.
"""

import re
import time

import pandas as pd

from src import config, db
from src.llm import client, explainer
from src.llm.evaluate_explanations import version_comparison

PROMPT_VERSION = "v2"

# A table row of the review file starts "| <number> | <decision id> |".
REVIEW_ROW = re.compile(r"^\|\s*\d+\s*\|\s*(\w+)\s*\|")


def reviewed_decision_ids(review_text):
    """The decision ids in a review file's table, in the file's order."""
    ids = []
    for line in review_text.splitlines():
        found = REVIEW_ROW.match(line)
        if found:
            ids.append(found.group(1))
    return ids


def decision_table(v1, v2):
    """One row per decision: v2's tokens, guardrail result and action next to v1's."""
    both = v1.merge(v2, on="decision_id", suffixes=("_v1", "_v2"))
    return pd.DataFrame({
        "decision_id": both["decision_id"],
        "review_reasons": both["review_reasons_v2"],
        "rule_action": both["rule_action_v2"],
        "action_v1": both["model_action_v1"],
        "action_v2": both["model_action_v2"],
        "guardrail_v1": both["guardrail_result_v1"],
        "guardrail_v2": both["guardrail_result_v2"],
        "rejected_items_v2": both["rejected_items_v2"],
        "prompt_tokens_v2": both["prompt_tokens_v2"],
        "completion_tokens_v2": both["completion_tokens_v2"],
        "total_tokens_v2": both["prompt_tokens_v2"] + both["completion_tokens_v2"],
        "from_cache_v2": both["from_cache_v2"],
    })


def main():
    start = time.perf_counter()
    ids = reviewed_decision_ids(config.LLM_REVIEW_EXPORT_PATH.read_text(encoding="utf-8"))
    print(f"{len(ids)} decisions from {config.LLM_REVIEW_EXPORT_PATH.relative_to(config.ROOT).as_posix()}; "
          f"asking {config.LLM_MODEL} with prompt {PROMPT_VERSION}.")

    con = db.connect(config.DB_PATH, read_only=True)
    cases = db.query_sql_file(con, "10_review_candidates.sql")
    v1 = db.read_table(con, "ai_explanations")
    con.close()   # closed while the model works, so the dashboard can still open the database

    v1 = v1[v1["decision_id"].isin(ids)].sort_values("decision_id", ignore_index=True)
    decisions = v1[["decision_id", "tier", "channels", "stratum", "in_sample"]]
    v2 = explainer.explain_decisions(cases[cases["decision_id"].isin(ids)], decisions,
                                     client.call_model, PROMPT_VERSION)
    v2["prompt_version"] = PROMPT_VERSION

    con = db.connect(config.DB_PATH)
    db.run_sql_file(con, "15_create_ai_explanations_v2.sql")
    db.load_table(con, "ai_explanations_v2", v2)
    db.save_table_csv(con, "ai_explanations_v2", config.AI_EXPLANATIONS_V2_CSV)
    con.close()

    comparison = version_comparison({"v1": v1, "v2": v2})
    decisions_v2 = decision_table(v1, v2)
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 20)
    print(f"\nPer decision (prompt v2; v1 shown for comparison), {time.perf_counter() - start:.1f} s:")
    print(decisions_v2.drop(columns=["review_reasons"]).to_string(index=False))
    print(f"\nModel {config.LLM_MODEL}: v1 vs v2 on the same {len(v2)} decisions "
          "(v1 numbers are from the v1 run; agreement uses the refined rule)")
    print(comparison.to_string(index=False))

    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    comparison.to_csv(config.PROCESSED_DIR / "llm_evaluation_v2_comparison.csv", index=False)
    decisions_v2.to_csv(config.PROCESSED_DIR / "llm_evaluation_v2_decisions.csv", index=False)
    print(f"\nSaved table ai_explanations_v2, "
          f"{config.AI_EXPLANATIONS_V2_CSV.relative_to(config.ROOT).as_posix()} and "
          f"{config.PROCESSED_DIR.relative_to(config.ROOT).as_posix()}/llm_evaluation_v2_*.csv. "
          "v1 results were not changed.")


if __name__ == "__main__":
    main()
