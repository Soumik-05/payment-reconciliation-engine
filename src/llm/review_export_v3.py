"""
review_export_v3.py - writes the prompt v3 answers for the reviewed decisions to
docs/ai_explanation_review_v3.md, each next to the v2 explanation of the same decision, with
empty yes/no and Notes columns for a person to mark. Same layout and row order as the v1 and
v2 review files, so row numbers match across all three.

The file is never overwritten: marks already filled in must not be lost. Delete the file to
make a fresh one. The v1 and v2 review files are only read, never changed.

Run:  python -m src.llm.review_export_v3   (after python -m src.llm.review_rerun v3)
"""

from src import config, db
from src.llm.review_export_v2 import comparison_rows
from src.llm.review_rerun import reviewed_decision_ids

V3_CHANGES = [
    "always state the payment amount, the order amount and the gap (if there is one), copied "
    "from the evidence",
    'never use the word "narration" for a non-bank payment (v2 only ruled out "bank narration")',
    "never copy example sentences from the instructions",
]
V3_RULES = ('the word "narration" when no payment is a bank payment, and an explanation that '
            "states none of the evidence's amounts (what was paid, what was ordered, or the gap)")


def review_markdown_v3(ids, v2, v3):
    """The v3 review file as Markdown: one row per decision, in the order of ids."""
    models = ", ".join(sorted(v3["model"].dropna().unique())) or "(no replies)"
    lines = [
        "# AI explanation review: prompt v3",
        "",
        f"**Model: {models}. Prompt version: v3.** The same {len(ids)} decisions as the v1 and "
        "v2 reviews (docs/ai_explanation_review.md, docs/ai_explanation_review_v2.md), asked "
        "again with prompt v3. The v2 explanation is shown next to the v3 one; the v1 and v2 "
        "answers and marks are unchanged.",
        "",
        "What prompt v3 adds to v2:",
        "",
        *[f"- {change}" for change in V3_CHANGES],
        "",
        "Guardrail for v3: as for v2 (numbers, IDs and true/false claims must match the evidence; "
        'no "confirmed", "is linked to" or "correct match"), and it also rejects '
        f"{V3_RULES}. A rejected answer is never shown to reviewers: they see the template. "
        "The v3 text below is the model's, with the guardrail's result.",
        "",
        "Each row shows the evidence the model was given, both explanations, the v3 action and "
        "true/false claims, the result of the automatic guardrail, and the action the review "
        "reason implies (rule).",
        "",
        "**To mark:** write **yes** in the last-but-one column if the v3 explanation is clear and "
        "correct for its evidence, **no** if not, and say why in Notes.",
        "",
        "Source: table ai_explanations_v3 (src/llm/review_rerun.py v3); v2 text from table "
        "ai_explanations_v2. Made by: python -m src.llm.review_export_v3",
        "",
        "| # | Decision | Evidence | v2 explanation | v3 explanation | v3 suggested action "
        "| Rule action | v3 guardrail (model's claims) | Clear and correct? (yes/no) | Notes |",
        "|---|---|---|---|---|---|---|---|---|---|",
        *comparison_rows(ids, v2, v3),
    ]
    return "\n".join(lines) + "\n"


def main():
    path = config.LLM_REVIEW_EXPORT_V3_PATH
    if path.exists():
        print(f"{path.relative_to(config.ROOT).as_posix()} already exists, so it was left unchanged "
              "(it may hold your marks). Delete it to make a fresh one.")
        return
    ids = reviewed_decision_ids(config.LLM_REVIEW_EXPORT_PATH.read_text(encoding="utf-8"))
    con = db.connect(config.DB_PATH, read_only=True)
    v2 = db.read_table(con, "ai_explanations_v2")
    v3 = db.read_table(con, "ai_explanations_v3")
    con.close()

    path.write_text(review_markdown_v3(ids, v2, v3), encoding="utf-8")
    print(f"Wrote {len(ids)} v2/v3 explanations to {path.relative_to(config.ROOT).as_posix()}")


if __name__ == "__main__":
    main()
