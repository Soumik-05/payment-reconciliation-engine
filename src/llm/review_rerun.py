"""
review_rerun.py - entry point: asks the model again, with a newer prompt version, about the
decisions a person reviewed in docs/ai_explanation_review.md (prompt v1), and compares the
versions on those decisions.

Run:  python -m src.llm.review_rerun v2
      python -m src.llm.review_rerun v3

Only those decisions are sent to the model (20), not all 1,047. Each version writes only its
own results; every other version's stay as they are:
  - its own table (v2: ai_explanations_v2, sql/15; v3: ai_explanations_v3, sql/16), with
    prompt_version on every row;
  - its own committed copy in data/ai/ (the database is not committed);
  - data/processed/llm_evaluation_<version>_comparison.csv and _decisions.csv.
v1 (table ai_explanations, from src/llm/explainer.py) is only read. Older versions' cached
answers stay valid because a prompt's text is never edited once it has run.

If the model becomes unavailable (for example the daily token limit), the decisions not yet
answered get the template and the run says how many were answered. The answers already given
are cached, so running it again later continues where it stopped.
"""

import re
import sys
import time

import pandas as pd

from src import config, db
from src.llm import client, explainer
from src.llm.evaluate_explanations import version_comparison

# Each version that can be re-run: its table, the SQL that creates it, its committed copy,
# and the earlier versions it is compared with (v1 is always the first).
RERUNS = {
    "v2": {"table": "ai_explanations_v2", "sql": "15_create_ai_explanations_v2.sql",
           "csv": config.AI_EXPLANATIONS_V2_CSV, "compare_with": ["v1"]},
    "v3": {"table": "ai_explanations_v3", "sql": "16_create_ai_explanations_v3.sql",
           "csv": config.AI_EXPLANATIONS_V3_CSV, "compare_with": ["v1", "v2"]},
}
TABLES = {"v1": "ai_explanations", **{version: run["table"] for version, run in RERUNS.items()}}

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


def decision_table(by_version):
    """One row per decision: every version's action and guardrail result, and the newest
    version's rejected items and tokens.

    by_version: e.g. {"v1": rows, "v2": rows, "v3": rows}, oldest first, one row per decision.
    """
    newest = list(by_version)[-1]
    rows = by_version[newest].set_index("decision_id")
    table = pd.DataFrame({"decision_id": rows.index, "rule_action": rows["rule_action"].values})
    for column, short in (("model_action", "action"), ("guardrail_result", "guardrail")):
        for version, version_rows in by_version.items():
            table[f"{short}_{version}"] = table["decision_id"].map(
                version_rows.set_index("decision_id")[column])
    table[f"rejected_items_{newest}"] = rows["rejected_items"].values
    table[f"prompt_tokens_{newest}"] = rows["prompt_tokens"].values
    table[f"completion_tokens_{newest}"] = rows["completion_tokens"].values
    table[f"total_tokens_{newest}"] = (rows["prompt_tokens"] + rows["completion_tokens"]).values
    table[f"from_cache_{newest}"] = rows["from_cache"].values
    return table


def main(version):
    run = RERUNS[version]
    start = time.perf_counter()
    ids = reviewed_decision_ids(config.LLM_REVIEW_EXPORT_PATH.read_text(encoding="utf-8"))
    print(f"{len(ids)} decisions from {config.LLM_REVIEW_EXPORT_PATH.relative_to(config.ROOT).as_posix()}; "
          f"asking {config.LLM_MODEL} with prompt {version}.")

    con = db.connect(config.DB_PATH, read_only=True)
    cases = db.query_sql_file(con, "10_review_candidates.sql")
    earlier = {}
    for old in run["compare_with"]:
        rows = db.read_table(con, TABLES[old])        # read only: never written here
        earlier[old] = rows[rows["decision_id"].isin(ids)].sort_values("decision_id", ignore_index=True)
    con.close()   # closed while the model works, so the dashboard can still open the database

    decisions = earlier["v1"][["decision_id", "tier", "channels", "stratum", "in_sample"]]
    new = explainer.explain_decisions(cases[cases["decision_id"].isin(ids)], decisions,
                                      client.call_model, version)
    new["prompt_version"] = version

    con = db.connect(config.DB_PATH)
    db.run_sql_file(con, run["sql"])
    db.load_table(con, run["table"], new)
    db.save_table_csv(con, run["table"], run["csv"])
    con.close()

    by_version = {**earlier, version: new}
    comparison = version_comparison(by_version)
    per_decision = decision_table(by_version)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(f"\nPer decision (prompt {version}; earlier versions shown for comparison), "
          f"{time.perf_counter() - start:.1f} s:")
    print(per_decision.to_string(index=False))
    print(f"\nModel {config.LLM_MODEL}: {', '.join(by_version)} on the same {len(new)} decisions "
          "(earlier numbers are from their own runs; agreement uses the refined rule)")
    print(comparison.to_string(index=False))

    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    comparison.to_csv(config.PROCESSED_DIR / f"llm_evaluation_{version}_comparison.csv", index=False)
    per_decision.to_csv(config.PROCESSED_DIR / f"llm_evaluation_{version}_decisions.csv", index=False)
    print(f"\nSaved table {run['table']}, {run['csv'].relative_to(config.ROOT).as_posix()} and "
          f"{config.PROCESSED_DIR.relative_to(config.ROOT).as_posix()}/llm_evaluation_{version}_*.csv. "
          "Earlier versions' results were not changed.")

    unavailable = int((new["guardrail_result"] == "model_unavailable").sum())
    if unavailable:
        print(f"\nSTOPPED EARLY: the model answered {len(new) - unavailable} of {len(new)} decisions; "
              f"{unavailable} got no answer (model unavailable, e.g. the daily token limit). "
              "Run again later: the answers already given are cached.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in RERUNS:
        sys.exit(f"Usage: python -m src.llm.review_rerun <version>, one of: {', '.join(RERUNS)}")
    main(sys.argv[1])
