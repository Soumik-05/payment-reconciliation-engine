"""
holdout.py - entry point: the held-out check of prompt v3.

Prompts v2 and v3 were written after reading the model's answers on the 20 decisions in
docs/ai_explanation_review.md, so their scores on those 20 are not an independent test. This
asks prompt v3 about 20 other decisions that were not used to write any prompt.

Run:  python -m src.llm.holdout

The held-out decisions are a stratified sample (by tier, channel and review reason; size and
seed in config.py) of v1's 150-decision evaluation sample, leaving out the 20 reviewed ones.
Only they are sent to the model. This writes only its own results:
  - table ai_explanations_v3_holdout (sql/17) and its committed copy in data/ai/;
  - data/processed/llm_evaluation_v3_holdout_comparison.csv and _decisions.csv, with v1's
    answers on the same decisions next to v3's.
Tables ai_explanations, ai_explanations_v2 and ai_explanations_v3 are never changed.

If the model becomes unavailable (for example the daily token limit), the decisions not yet
answered get the template and the run says how many were answered. The answers already given
are cached, so running it again later continues where it stopped.
"""

import time

import pandas as pd

from src import config, db
from src.llm import client, explainer
from src.llm.evaluate_explanations import version_comparison
from src.llm.review_rerun import decision_table, reviewed_decision_ids
from src.llm.sample import held_out_sample

PROMPT_VERSION = "v3"
TABLE = "ai_explanations_v3_holdout"
SQL_FILE = "17_create_ai_explanations_v3_holdout.sql"
OUTPUT_NAME = "llm_evaluation_v3_holdout"


def main():
    start = time.perf_counter()
    reviewed = reviewed_decision_ids(config.LLM_REVIEW_EXPORT_PATH.read_text(encoding="utf-8"))

    con = db.connect(config.DB_PATH, read_only=True)
    cases = db.query_sql_file(con, "10_review_candidates.sql")
    v1 = db.read_table(con, "ai_explanations")       # read only: never written here
    con.close()   # closed while the model works, so the dashboard can still open the database

    sample = v1[v1["in_sample"].astype(bool)]
    not_reviewed = int((~sample["decision_id"].isin(reviewed)).sum())
    ids = held_out_sample(sample, reviewed, config.LLM_HOLDOUT_SIZE, config.LLM_HOLDOUT_SEED)
    v1_rows = sample[sample["decision_id"].isin(ids)].sort_values("decision_id", ignore_index=True)
    print(f"{len(ids)} held-out decisions: a stratified sample (seed {config.LLM_HOLDOUT_SEED}) of the "
          f"{not_reviewed} evaluation-sample decisions not in the review "
          f"({len(sample) - not_reviewed} reviewed ones left out). "
          f"Asking {config.LLM_MODEL} with prompt {PROMPT_VERSION}.")
    print(v1_rows["stratum"].value_counts().to_string())

    decisions = v1_rows[["decision_id", "tier", "channels", "stratum", "in_sample"]]
    new = explainer.explain_decisions(cases[cases["decision_id"].isin(ids)], decisions,
                                      client.call_model, PROMPT_VERSION)
    new["prompt_version"] = PROMPT_VERSION

    con = db.connect(config.DB_PATH)
    db.run_sql_file(con, SQL_FILE)
    db.load_table(con, TABLE, new)
    db.save_table_csv(con, TABLE, config.AI_EXPLANATIONS_V3_HOLDOUT_CSV)
    con.close()

    by_version = {"v1": v1_rows, PROMPT_VERSION: new}
    comparison = version_comparison(by_version)
    per_decision = decision_table(by_version)
    per_decision.insert(1, "stratum", per_decision["decision_id"].map(new.set_index("decision_id")["stratum"]))
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(f"\nPer held-out decision (prompt {PROMPT_VERSION}; v1 shown for comparison), "
          f"{time.perf_counter() - start:.1f} s:")
    print(per_decision.to_string(index=False))
    print(f"\nModel {config.LLM_MODEL}: v1 and {PROMPT_VERSION} on the same {len(new)} held-out decisions "
          "(v1 numbers are from its own run; agreement uses the refined rule)")
    print(comparison.to_string(index=False))

    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    comparison.to_csv(config.PROCESSED_DIR / f"{OUTPUT_NAME}_comparison.csv", index=False)
    per_decision.to_csv(config.PROCESSED_DIR / f"{OUTPUT_NAME}_decisions.csv", index=False)
    print(f"\nSaved table {TABLE}, "
          f"{config.AI_EXPLANATIONS_V3_HOLDOUT_CSV.relative_to(config.ROOT).as_posix()} and "
          f"{config.PROCESSED_DIR.relative_to(config.ROOT).as_posix()}/{OUTPUT_NAME}_*.csv. "
          "No other version's results were changed.")

    unavailable = int((new["guardrail_result"] == "model_unavailable").sum())
    if unavailable:
        print(f"\nSTOPPED EARLY: the model answered {len(new) - unavailable} of {len(new)} decisions; "
              f"{unavailable} got no answer (model unavailable, e.g. the daily token limit). "
              "Run again later: the answers already given are cached.")


if __name__ == "__main__":
    main()
