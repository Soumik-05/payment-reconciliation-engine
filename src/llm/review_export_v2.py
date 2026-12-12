"""
review_export_v2.py - writes the prompt v2 answers for the reviewed decisions to
docs/ai_explanation_review_v2.md, each next to the v1 explanation of the same decision, with
empty yes/no and Notes columns for a person to mark. Same layout as the v1 review file, in
the same row order, so row numbers match.

The file is never overwritten: marks already filled in must not be lost. Delete the file to
make a fresh one. The v1 review file is only read, never changed.

Run:  python -m src.llm.review_export_v2   (after python -m src.llm.review_rerun)
"""

import json

from src import config, db
from src.llm.review_export import cell, claims_text, evidence_lines
from src.llm.review_rerun import reviewed_decision_ids

V2_CHANGES = [
    'never call a match "confirmed", "correct" or "linked"; say what the reviewer must check',
    '"bank narration" only for bank payments; otherwise the wallet, gateway or platform record',
    'check_overpayment described as "paid more than every possible order"',
]
V2_RULES = ('the guardrail also rejects an explanation containing "confirmed", "is linked to" '
            'or "correct match", or "bank narration" when no payment is a bank payment')


def model_text(value):
    return cell(value) if isinstance(value, str) else "(no valid reply)"


def comparison_rows(ids, before, after):
    """The table rows of a version review file, one per decision in the order of ids: the
    earlier version's model text next to the newer one's, the newer version's action,
    guardrail result and claims, and empty mark columns. Also used by review_export_v3.py."""
    before = before.set_index("decision_id")
    after = after.set_index("decision_id")
    lines = []
    for number, decision_id in enumerate(ids, start=1):
        old, new = before.loc[decision_id], after.loc[decision_id]
        evidence = "<br>".join(cell(line) for line in evidence_lines(json.loads(new["evidence"])))
        claims = claims_text(new["model_claims"]) if isinstance(new["model_claims"], str) else "-"
        result = new["guardrail_result"]
        if isinstance(new["rejected_items"], str):
            result = f"{result}: {cell(new['rejected_items'])}"
        action = new["model_action"] if isinstance(new["model_action"], str) else "-"
        lines.append(
            f"| {number} | {decision_id} | {evidence} | {model_text(old['model_explanation'])} "
            f"| {model_text(new['model_explanation'])} | {action} | {new['rule_action']} "
            f"| {result}<br>({claims}) |  |  |"
        )
    return lines


def review_markdown_v2(ids, v1, v2):
    """The v2 review file as Markdown: one row per decision, in the order of ids."""
    models = ", ".join(sorted(v2["model"].dropna().unique())) or "(no replies)"
    lines = [
        "# AI explanation review: prompt v2",
        "",
        f"**Model: {models}. Prompt version: v2.** The same {len(ids)} decisions as the v1 review "
        "(docs/ai_explanation_review.md), asked again with prompt v2. The v1 explanation is shown "
        "next to the v2 one; v1's answers and marks are unchanged.",
        "",
        "What changed in prompt v2:",
        "",
        *[f"- {change}" for change in V2_CHANGES],
        "",
        f"Guardrail for v2: as for v1 (numbers, IDs and true/false claims must match the evidence), "
        f"and {V2_RULES}. A rejected answer is never shown to reviewers: they see the template. "
        "The v2 text below is the model's, with the guardrail's result.",
        "",
        "Each row shows the evidence the model was given, both explanations, the v2 action and "
        "true/false claims, the result of the automatic guardrail, and the action the review "
        "reason implies (rule).",
        "",
        "**To mark:** write **yes** in the last-but-one column if the v2 explanation is clear and "
        "correct for its evidence, **no** if not, and say why in Notes.",
        "",
        "Source: table ai_explanations_v2 (src/llm/review_rerun.py); v1 text from table "
        "ai_explanations. Made by: python -m src.llm.review_export_v2",
        "",
        "| # | Decision | Evidence | v1 explanation | v2 explanation | v2 suggested action "
        "| Rule action | v2 guardrail (model's claims) | Clear and correct? (yes/no) | Notes |",
        "|---|---|---|---|---|---|---|---|---|---|",
        *comparison_rows(ids, v1, v2),
    ]
    return "\n".join(lines) + "\n"


def main():
    path = config.LLM_REVIEW_EXPORT_V2_PATH
    if path.exists():
        print(f"{path.relative_to(config.ROOT).as_posix()} already exists, so it was left unchanged "
              "(it may hold your marks). Delete it to make a fresh one.")
        return
    ids = reviewed_decision_ids(config.LLM_REVIEW_EXPORT_PATH.read_text(encoding="utf-8"))
    con = db.connect(config.DB_PATH, read_only=True)
    v1 = db.read_table(con, "ai_explanations")
    v2 = db.read_table(con, "ai_explanations_v2")
    con.close()

    path.write_text(review_markdown_v2(ids, v1, v2), encoding="utf-8")
    print(f"Wrote {len(ids)} v1/v2 explanations to {path.relative_to(config.ROOT).as_posix()}")


if __name__ == "__main__":
    main()
