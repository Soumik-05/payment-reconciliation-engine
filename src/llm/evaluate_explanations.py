"""
evaluate_explanations.py - how far can the AI explanations be trusted, and what did they cost?

Reads the ai_explanations table written by src/llm/explainer.py. The model is asked only
about a stratified sample of decisions (in_sample), so every measure below is on that sample:
  - action agreement: how often the model's suggested action is the one the review reason
    implies (rule_action), out of the sample decisions with a valid reply. The rule was
    refined after reviewing the disagreements (see RULE_REFINEMENT), so agreement with the
    first rule (first_rule_action) is reported too;
  - guardrail rejection rates: explanations rejected because they used a number or ID that
    is not in their evidence packet, or because a true/false claim contradicts it, out of
    the same replies;
  - cost: API requests, tokens and seconds behind the sample's answers. Answers taken from
    the cache keep the numbers of the request that first produced them.
A composition table shows the mix of tiers, channels and review reasons in all decisions,
in the sample, and in the sample decisions the model answered (if the model stopped early,
the answered ones are fewer and may not have the sample's mix). No ground truth is used:
the yardstick is the matcher's own review reason.

Run:  python -m src.llm.evaluate_explanations
"""

import json

import pandas as pd

from src import config, db
from src.llm.explainer import evidence_amounts
from src.llm.guardrail import (amounts_in_text, narration_words, overconfident_phrases,
                               unstated_amounts, wrong_channel_words)

RULE_REFINEMENT = (
    "The rule was refined after reviewing the model's disagreements: when every payment is "
    "more than every possible order, the rule now gives check_overpayment (no order fits), "
    "where the first rule gave pick_between_orders."
)


def share(part, whole):
    """part / whole as a percentage with 1 decimal, or None when whole is 0."""
    return round(100 * part / whole, 1) if whole else None


def sample_of(explanations):
    """The decisions in the stratified sample: the only ones the model was asked about."""
    return explanations[explanations["in_sample"].astype(bool)]


def models_used(explanations):
    """The model(s) that wrote the sample's replies, e.g. "openai/gpt-oss-20b"."""
    models = sample_of(explanations)["model"].dropna().unique()
    return ", ".join(sorted(models)) if len(models) else "(no replies)"


def quality_table(explanations):
    """Coverage, agreement and guardrail counts, each as part, whole and pct."""
    sample = sample_of(explanations)
    replied = sample[sample["guardrail_result"] != "model_unavailable"]
    answered = replied[replied["model_action"].notna()]
    agree = (answered["model_action"] == answered["rule_action"]).sum()
    agree_first = (answered["model_action"] == answered["first_rule_action"]).sum()
    result = answered["guardrail_result"]
    rows = [
        ("decisions in the sample (out of all decisions)", len(sample), len(explanations)),
        ("sample decisions with a reply from the model", len(replied), len(sample)),
        ("valid replies (out of all replies)", len(answered), len(replied)),
        ("suggested action agrees with review reason: first rule (before refinement)", agree_first, len(answered)),
        ("suggested action agrees with review reason: refined rule (after)", agree, len(answered)),
        ("sample decisions whose rule action changed with the refinement",
         (sample["rule_action"] != sample["first_rule_action"]).sum(), len(sample)),
        ("guardrail rejected: number or ID not in evidence", (result == "unknown_number_or_id").sum(), len(answered)),
        ("guardrail rejected: claim contradicts evidence", (result == "claim_contradicts_evidence").sum(), len(answered)),
        ("rejected: explanation too long", (result == "too_long").sum(), len(answered)),
        ("explanations shown as template (out of all decisions)", (explanations["source"] == "template").sum(), len(explanations)),
    ]
    table = pd.DataFrame(rows, columns=["measure", "part", "whole"])
    table["pct"] = [share(part, whole) for part, whole in zip(table["part"], table["whole"])]
    return table


def composition_table(explanations):
    """For each tier, channel and review reason: its share of all decisions, of the sample,
    and of the sample decisions the model answered."""
    sample = sample_of(explanations)
    answered = sample[sample["model_action"].notna()]
    parts = []
    for dimension in ["tier", "channels", "review_reasons"]:
        part = pd.DataFrame({
            "all_decisions": explanations[dimension].value_counts(),
            "sample": sample[dimension].value_counts(),
            "answered": answered[dimension].value_counts(),
        }).fillna(0).astype(int)
        part["all_pct"] = (100 * part["all_decisions"] / len(explanations)).round(1)
        part["sample_pct"] = (100 * part["sample"] / len(sample)).round(1)
        part["answered_pct"] = [share(n, len(answered)) for n in part["answered"]]
        parts.append(part.rename_axis("value").reset_index().assign(dimension=dimension))
    table = pd.concat(parts, ignore_index=True)
    return table[["dimension", "value", "all_decisions", "all_pct", "sample", "sample_pct",
                  "answered", "answered_pct"]]


def agreement_by_action(explanations):
    """For each action the review reason implies: how often the model suggested the same."""
    sample = sample_of(explanations)
    answered = sample[sample["model_action"].notna()]
    table = (
        answered.assign(agrees=answered["model_action"] == answered["rule_action"])
        .groupby("rule_action")
        .agg(answered=("agrees", "size"), agrees=("agrees", "sum"))
        .reset_index()
    )
    table["pct"] = [share(part, whole) for part, whole in zip(table["agrees"], table["answered"])]
    return table


def cost_table(explanations):
    """API requests, tokens and time behind the sample's answers.

    Requests that failed (network down) count too: they were sent. Sums skip empty values.
    """
    sample = sample_of(explanations)
    new = sample[sample["from_cache"].isin([False])]   # sent to the API in the latest run
    prompt_tokens = int(sample["prompt_tokens"].sum())
    completion_tokens = int(sample["completion_tokens"].sum())
    requests = int(sample["api_attempts"].sum())
    seconds = float(sample["api_seconds"].sum())
    rows = [
        ("model that wrote the answers", models_used(explanations)),
        ("API requests behind the sample's answers, including retries", requests),
        ("API requests made in the latest run (the rest came from the cache)", int(new["api_attempts"].sum())),
        ("prompt tokens", prompt_tokens),
        ("completion tokens (includes thinking)", completion_tokens),
        ("total tokens", prompt_tokens + completion_tokens),
        ("seconds waiting for the API, including retry waits", round(seconds, 1)),
        ("average seconds per API request", round(seconds / requests, 2) if requests else None),
    ]
    # dtype=object keeps whole numbers whole (563, not 563.0) next to decimals like 2.56.
    return pd.DataFrame(rows, columns=["measure", "value"], dtype=object)


def breaks_wording_rules(row):
    """Does the model's text break a v2 wording rule? Checked on any version's text, so v1's
    answers can be measured against the rules written after reviewing them."""
    if pd.isna(row["model_explanation"]):
        return False
    channels = {p["channel"] for p in json.loads(row["evidence"])["payments"]}
    return bool(overconfident_phrases(row["model_explanation"])
                or wrong_channel_words(row["model_explanation"], channels))


def breaks_v3_rules(row):
    """Does the model's text break a v3 rule (v2's wording rules, the word "narration" for a
    non-bank payment, or no amount from the evidence)? Checked on any version's text."""
    if pd.isna(row["model_explanation"]):
        return False
    text = row["model_explanation"]
    packet = json.loads(row["evidence"])
    channels = {p["channel"] for p in packet["payments"]}
    return bool(overconfident_phrases(text) or narration_words(text, channels)
                or unstated_amounts(text, evidence_amounts(packet)))


def stated_amounts(row):
    """Which of the evidence's amounts the model's text states, as true/false values:
    any: at least one amount (paid, ordered, or a gap);
    all: the payment amount, the order amount, and the gap if there is one (what v3 asks);
    has_gap: the evidence has a gap that is not zero; gap: the text states one of the gaps."""
    packet = json.loads(row["evidence"])
    numbers = amounts_in_text(row["model_explanation"])
    paid = {float(p["paid_rs"]) for p in packet["payments"]}
    ordered = {float(o["order_rs"]) for o in packet["orders"]}
    gaps = {abs(float(pair["gap_rs"])) for pair in packet["pairs"]} - {0.0}
    states_gap = bool(numbers & gaps)
    return pd.Series({
        "any": bool(numbers & evidence_amounts(packet)),
        "all": bool(numbers & paid) and bool(numbers & ordered) and (states_gap or not gaps),
        "has_gap": bool(gaps),
        "gap": states_gap,
    })


def version_measures(rows):
    """Quality and cost of one prompt version's answers, one row per decision."""
    answered = rows[rows["model_action"].notna()]
    result = answered["guardrail_result"]
    agree = int((answered["model_action"] == answered["rule_action"]).sum())
    total_tokens = rows["prompt_tokens"] + rows["completion_tokens"]
    if len(answered):
        stated = answered.apply(stated_amounts, axis=1)
        breaks_v2 = int(answered.apply(breaks_wording_rules, axis=1).sum())
        breaks_v3 = int(answered.apply(breaks_v3_rules, axis=1).sum())
    else:
        stated = pd.DataFrame({"any": [], "all": [], "has_gap": [], "gap": []}, dtype=bool)
        breaks_v2 = breaks_v3 = 0

    def mean(values):
        return round(float(values.mean()), 1) if values.notna().any() else None

    return {
        "decisions": len(rows),
        "valid replies": len(answered),
        "shown from the model (passed every guardrail check)": int((rows["source"] == "model").sum()),
        "rejected: number or ID not in evidence": int((result == "unknown_number_or_id").sum()),
        "rejected: claim contradicts evidence": int((result == "claim_contradicts_evidence").sum()),
        "rejected: overconfident wording (v2 rule)": int((result == "overconfident_wording").sum()),
        "rejected: wrong channel vocabulary (v2 and v3 rule)": int((result == "wrong_channel_vocabulary").sum()),
        "rejected: no amount from the evidence (v3 rule)": int((result == "no_evidence_amount").sum()),
        "rejected: too long": int((result == "too_long").sum()),
        "model text breaking a v2 wording rule (checked on every version)": breaks_v2,
        "model text breaking a v3 rule (checked on every version)": breaks_v3,
        "model text stating an amount from the evidence": int(stated["any"].sum()),
        "model text stating payment amount, order amount and gap (if any)": int(stated["all"].sum()),
        "decisions with a gap between payment and order": int(stated["has_gap"].sum()),
        "of those, model text stating the gap": int((stated["has_gap"] & stated["gap"]).sum()),
        "suggested action agrees with the refined rule": agree,
        "agreement with the refined rule, % of valid replies": share(agree, len(answered)),
        "prompt tokens per decision (mean)": mean(rows["prompt_tokens"]),
        "completion tokens per decision (mean, includes thinking)": mean(rows["completion_tokens"]),
        "total tokens per decision (mean)": mean(total_tokens),
        "total tokens": int(total_tokens.sum()),
        "API requests, including retries": int(rows["api_attempts"].sum()),
        "seconds waiting for the API": round(float(rows["api_seconds"].sum()), 1),
    }


def version_comparison(by_version):
    """The same measures for each prompt version, side by side, on the same decisions.

    by_version: e.g. {"v1": rows, "v2": rows}, each one row per decision.
    """
    measures = {version: version_measures(rows) for version, rows in by_version.items()}
    names = list(next(iter(measures.values())))
    rows = [[name, *[measures[version][name] for version in measures]] for name in names]
    # dtype=object keeps whole numbers whole (20, not 20.0) next to decimals.
    return pd.DataFrame(rows, columns=["measure", *measures], dtype=object)


def main():
    con = db.connect(config.DB_PATH, read_only=True)
    explanations = db.read_table(con, "ai_explanations")
    con.close()

    sample = sample_of(explanations)
    answered = sample[sample["model_action"].notna()]
    tables = {
        "quality": quality_table(explanations),
        "composition": composition_table(explanations),
        "agreement_by_action": agreement_by_action(explanations),
        "action_matrix": pd.crosstab(sample["rule_action"],
                                     sample["model_action"].fillna("(no valid reply)")),
        "cost": cost_table(explanations),
    }
    pd.set_option("display.width", 160)
    print(f"AI explanations: {len(explanations):,} review decisions; the model was asked about "
          f"a stratified sample of {len(sample):,}.")
    print(f"MODEL: {models_used(explanations)}")
    print(f"EVALUATED ON {len(answered):,} DECISIONS: the sample decisions the model answered "
          f"({len(sample) - len(answered):,} of the {len(sample):,} have no answer yet).")
    print(f"RULE REFINED: {RULE_REFINEMENT} Agreement is shown with the first rule and the "
          "refined one; every other table uses the refined rule.\n")
    print(f"Quality on the sample: {len(answered):,} answered decisions (pct = part / whole)")
    print(tables["quality"].to_string(index=False))
    print(f"\nMix of all decisions, the sample, and the {len(answered):,} answered decisions")
    print(tables["composition"].to_string(index=False))
    print(f"\nAgreement by the action the review reason implies ({len(answered):,} answered decisions)")
    print(tables["agreement_by_action"].to_string(index=False))
    print(f"\nReview-reason action (rows) vs model's action (columns), all {len(sample):,} sample decisions")
    print(tables["action_matrix"].to_string())
    print(f"\nCost of the sample's answers ({len(answered):,} answered decisions, failed requests included)")
    print(tables["cost"].to_string(index=False))

    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_csv(config.PROCESSED_DIR / f"llm_evaluation_{name}.csv",
                     index=(name == "action_matrix"))
    print(f"\nSaved to {config.PROCESSED_DIR.relative_to(config.ROOT)}/llm_evaluation_*.csv")


if __name__ == "__main__":
    main()
