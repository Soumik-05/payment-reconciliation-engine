"""
review_export_v3_holdout.py - writes the prompt v3 answers for the held-out decisions to
docs/ai_explanation_review_v3_holdout.md, with the evidence the model was given and empty
yes/no and Notes columns for a person to mark. Same layout as the v1 review file.

The held-out decisions were not used to write any prompt (src/llm/holdout.py), so their row
numbers do not match the earlier review files.

The file is never overwritten: marks already filled in must not be lost. Delete the file to
make a fresh one.

Run:  python -m src.llm.review_export_v3_holdout   (after python -m src.llm.holdout)
"""

import json

from src import config, db
from src.llm.review_export import cell, claims_text, evidence_lines
from src.llm.review_export_v2 import model_text
from src.llm.review_export_v3 import V3_RULES
from src.llm.review_rerun import reviewed_decision_ids


def holdout_rows(rows):
    """The table rows, one per decision sorted by decision_id: the evidence, the v3 text,
    action, guardrail result (with what it rejected) and claims, and empty mark columns."""
    lines = []
    for number, row in enumerate(rows.sort_values("decision_id").to_dict("records"), start=1):
        evidence = "<br>".join(cell(line) for line in evidence_lines(json.loads(row["evidence"])))
        claims = claims_text(row["model_claims"]) if isinstance(row["model_claims"], str) else "-"
        result = row["guardrail_result"]
        if isinstance(row["rejected_items"], str):
            result = f"{result}: {cell(row['rejected_items'])}"
        action = row["model_action"] if isinstance(row["model_action"], str) else "-"
        lines.append(
            f"| {number} | {row['decision_id']} | {evidence} | {model_text(row['model_explanation'])} "
            f"| {action} | {row['rule_action']} | {result}<br>({claims}) |  |  |"
        )
    return lines


def review_markdown_v3_holdout(rows, left_out):
    """The held-out review file as Markdown. left_out: how many reviewed decisions were left
    out of the evaluation sample before picking."""
    models = ", ".join(sorted(rows["model"].dropna().unique())) or "(no replies)"
    lines = [
        "# AI explanation review: prompt v3, held-out decisions",
        "",
        f"**Model: {models}. Prompt version: v3.** {len(rows)} decisions that were not used to "
        "write any prompt: a stratified sample (by tier, channel and review reason, seed "
        f"{config.LLM_HOLDOUT_SEED}) of the {config.LLM_SAMPLE_SIZE}-decision evaluation sample, "
        f"leaving out the {left_out} decisions of the earlier reviews "
        "(docs/ai_explanation_review.md, _v2.md and _v3.md). These are different decisions, so "
        "the row numbers do not match the earlier reviews.",
        "",
        "Guardrail for v3: numbers, IDs and true/false claims must match the evidence; no "
        '"confirmed", "is linked to" or "correct match"; and it rejects '
        f"{V3_RULES}. A rejected answer is never shown to reviewers: they see the template. "
        "The v3 text below is the model's, with the guardrail's result.",
        "",
        "Each row shows the evidence the model was given, the v3 explanation, action and "
        "true/false claims, the result of the automatic guardrail, and the action the review "
        "reason implies (rule).",
        "",
        "**To mark:** write **yes** in the last-but-one column if the v3 explanation is clear and "
        "correct for its evidence, **no** if not, and say why in Notes.",
        "",
        "Source: table ai_explanations_v3_holdout (src/llm/holdout.py). "
        "Made by: python -m src.llm.review_export_v3_holdout",
        "",
        "| # | Decision | Evidence | v3 explanation | v3 suggested action | Rule action "
        "| v3 guardrail (model's claims) | Clear and correct? (yes/no) | Notes |",
        "|---|---|---|---|---|---|---|---|---|",
        *holdout_rows(rows),
    ]
    return "\n".join(lines) + "\n"


def main():
    path = config.LLM_REVIEW_EXPORT_V3_HOLDOUT_PATH
    if path.exists():
        print(f"{path.relative_to(config.ROOT).as_posix()} already exists, so it was left unchanged "
              "(it may hold your marks). Delete it to make a fresh one.")
        return
    reviewed = reviewed_decision_ids(config.LLM_REVIEW_EXPORT_PATH.read_text(encoding="utf-8"))
    con = db.connect(config.DB_PATH, read_only=True)
    rows = db.read_table(con, "ai_explanations_v3_holdout")
    con.close()
    if rows["decision_id"].isin(reviewed).any():
        raise ValueError("A held-out decision is also a reviewed one: run python -m src.llm.holdout again.")

    path.write_text(review_markdown_v3_holdout(rows, len(reviewed)), encoding="utf-8")
    print(f"Wrote {len(rows)} held-out v3 explanations to {path.relative_to(config.ROOT).as_posix()}")


if __name__ == "__main__":
    main()
