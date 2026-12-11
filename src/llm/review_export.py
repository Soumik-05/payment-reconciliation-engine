"""
review_export.py - writes random AI explanations from the evaluation sample, with the
evidence the model was given, to docs/ai_explanation_review.md, so a person can mark each one
as clear and correct (yes/no). This is the human check, next to the automatic ones.

The file is never overwritten: marks already filled in must not be lost. Delete the file to
make a fresh one.

Run:  python -m src.llm.review_export
"""

import json

from src import config, db


def cell(text):
    """Text that is safe inside a Markdown table cell (a | would start a new column)."""
    return str(text).replace("|", "\\|").replace("\n", " ")


def yes_no(flag):
    return "yes" if flag else "no"


def evidence_lines(packet):
    """The evidence the model saw, as short readable lines (the JSON is in ai_explanations)."""
    lines = []
    for p in packet["payments"]:
        store = p["store"] or "not shown"
        lines.append(f"Payment {p['id']}: ₹{p['paid_rs']} paid {p['paid_on']}, "
                     f"{p['channel']}, store {store}; {p['reason']}")
    for o in packet["orders"]:
        lines.append(f"Order {o['id']}: ₹{o['order_rs']} ordered {o['ordered_on']}, store {o['store']}")
    for pair in packet["pairs"]:
        lines.append(f"{pair['payment']} vs {pair['order']}: gap ₹{pair['gap_rs']} "
                     f"(paid {pair['paid']}), reference matches {yes_no(pair['reference_matches'])}, "
                     f"store matches {yes_no(pair['store_matches'])}")
    return lines


def claims_text(model_claims):
    """The model's true/false claims in short words, e.g. reference no, store yes, amount no."""
    claims = json.loads(model_claims)
    return ", ".join(f"{name.replace('_matches', '')} {yes_no(value)}" for name, value in claims.items())


def review_markdown(rows, answered, sample_size):
    """The review file as Markdown text: one table row per explanation, last columns blank.

    answered: how many sample decisions the model answered, so the file says what the
    explanations were picked from.
    """
    models = ", ".join(sorted(rows["model"].dropna().unique()))
    not_answered = "all answered" if answered == sample_size else f"{sample_size - answered} not answered"
    lines = [
        "# AI explanation review",
        "",
        f"**Model: {models}.** **Picked from {answered} answered decisions** of the "
        f"{sample_size}-decision stratified evaluation sample ({not_answered}). "
        f"{len(rows)} explanations picked at random (seed {config.LLM_SEED}).",
        "",
        "Each row shows the evidence the model was given, the explanation, "
        "action and true/false claims it wrote, the result of the automatic guardrail, and the "
        "action the review reason implies (rule).",
        "",
        "**To mark:** write **yes** in the last-but-one column if the explanation is clear and "
        "correct for its evidence, **no** if not, and say why in Notes.",
        "",
        "Source: table ai_explanations (src/llm/explainer.py). "
        "Made by: python -m src.llm.review_export",
        "",
        "| # | Decision | Evidence | AI explanation | Suggested action | Rule action "
        "| Guardrail (model's claims) | Clear and correct? (yes/no) | Notes |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for number, row in enumerate(rows.itertuples(), start=1):
        evidence = "<br>".join(cell(line) for line in evidence_lines(json.loads(row.evidence)))
        lines.append(
            f"| {number} | {row.decision_id} | {evidence} | {cell(row.model_explanation)} "
            f"| {row.model_action} | {row.rule_action} "
            f"| {row.guardrail_result}<br>({claims_text(row.model_claims)}) |  |  |"
        )
    return "\n".join(lines) + "\n"


def main():
    path = config.LLM_REVIEW_EXPORT_PATH
    if path.exists():
        print(f"{path.relative_to(config.ROOT)} already exists, so it was left unchanged "
              "(it may hold your marks). Delete it to make a fresh one.")
        return
    con = db.connect(config.DB_PATH, read_only=True)
    explanations = db.read_table(con, "ai_explanations")
    con.close()

    sample = explanations[explanations["in_sample"].astype(bool)]
    with_text = sample[sample["model_explanation"].notna()]
    size = min(config.LLM_REVIEW_EXPORT_SIZE, len(with_text))   # fewer if few were answered
    picked = with_text.sample(n=size, random_state=config.LLM_SEED).sort_values("decision_id")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(review_markdown(picked, len(with_text), len(sample)), encoding="utf-8")
    print(f"Wrote {len(picked)} explanations to {path.relative_to(config.ROOT)}")


if __name__ == "__main__":
    main()
