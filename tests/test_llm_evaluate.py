"""Tests for the AI explanation evaluation (src/llm/evaluate_explanations.py)."""

import pandas as pd

from src.llm import evaluate_explanations


def row(rule, model_action, result, source, from_cache=False, attempts=1, seconds=1.0,
        in_sample=True, tier="1 quick confirm", first_rule=None):
    has_reply = result not in ("model_unavailable", "not_in_sample")
    return {"rule_action": rule, "first_rule_action": first_rule or rule,
            "model_action": model_action, "guardrail_result": result,
            "source": source, "from_cache": from_cache if has_reply else None,
            "api_attempts": attempts if has_reply else None,
            "prompt_tokens": 500 if has_reply else None,
            "completion_tokens": 100 if has_reply else None,
            "api_seconds": seconds if has_reply else None,
            "model": "test-model" if has_reply else None,
            "in_sample": in_sample, "tier": tier, "channels": "gateway",
            "review_reasons": "narration_truncated"}


EXPLANATIONS = pd.DataFrame([
    row("confirm_match", "confirm_match", "passed", "model"),
    row("confirm_match", "pick_between_orders", "passed", "model", from_cache=True),
    row("check_duplicate", "check_duplicate", "unknown_number_or_id", "template", attempts=2,
        tier="3 money question"),
    row("check_duplicate", None, "invalid_reply", "template", tier="3 money question"),
    row("confirm_match", None, "model_unavailable", "template"),
    # The model went down on this decision after 6 failed requests: no reply, but they count.
    {**row("pick_between_orders", None, "model_unavailable", "template", tier="2 pairing only"),
     "from_cache": False, "api_attempts": 6, "api_seconds": 60.0},
    # Outside the sample: never sent to the model, so it must not count anywhere.
    row("confirm_match", None, "not_in_sample", "template", in_sample=False),
    row("confirm_match", None, "not_in_sample", "template", in_sample=False),
])


def measure(table, name):
    return table.set_index("measure").loc[name]


def test_rates_use_the_sample_and_valid_replies_only():
    quality = evaluate_explanations.quality_table(EXPLANATIONS)
    assert measure(quality, "decisions in the sample (out of all decisions)")[["part", "whole"]].tolist() == [6, 8]
    assert measure(quality, "sample decisions with a reply from the model")[["part", "whole"]].tolist() == [4, 6]
    agree = measure(quality, "suggested action agrees with review reason: refined rule (after)")
    assert agree[["part", "whole", "pct"]].tolist() == [2, 3, 66.7]
    rejected = measure(quality, "guardrail rejected: number or ID not in evidence")
    assert rejected[["part", "whole", "pct"]].tolist() == [1, 3, 33.3]
    template = measure(quality, "explanations shown as template (out of all decisions)")
    assert template[["part", "whole"]].tolist() == [6, 8]


def test_composition_compares_sample_with_all_decisions():
    table = evaluate_explanations.composition_table(EXPLANATIONS)
    tiers = table[table["dimension"] == "tier"].set_index("value")
    assert tiers.loc["1 quick confirm", ["all_decisions", "sample"]].tolist() == [5, 3]
    assert tiers.loc["1 quick confirm", "sample_pct"] == 50.0      # 3 of the 6 in the sample
    # 3 decisions have a model action; 2 of them are tier 1.
    assert tiers.loc["1 quick confirm", ["answered", "answered_pct"]].tolist() == [2, 66.7]


def test_agreement_by_action():
    table = evaluate_explanations.agreement_by_action(EXPLANATIONS).set_index("rule_action")
    assert table.loc["confirm_match", ["answered", "agrees", "pct"]].tolist() == [2, 1, 50.0]
    assert table.loc["check_duplicate", ["answered", "agrees", "pct"]].tolist() == [1, 1, 100.0]


def test_cost_counts_retries_tokens_and_cache_in_the_sample():
    cost = evaluate_explanations.cost_table(EXPLANATIONS).set_index("measure")["value"]
    assert cost["API requests behind the sample's answers, including retries"] == 5 + 6
    assert cost["API requests made in the latest run (the rest came from the cache)"] == 4 + 6
    assert cost["total tokens"] == 4 * 600
    assert cost["seconds waiting for the API, including retry waits"] == 4 * 1.0 + 60.0
    assert cost["model that wrote the answers"] == "test-model"   # from the rows, not config


def test_claim_rejections_are_counted_separately():
    explanations = pd.concat([EXPLANATIONS, pd.DataFrame([
        row("check_overpayment", "check_overpayment", "claim_contradicts_evidence", "template")])],
        ignore_index=True)
    quality = evaluate_explanations.quality_table(explanations)
    claims = measure(quality, "guardrail rejected: claim contradicts evidence")
    assert claims[["part", "whole"]].tolist() == [1, 4]      # 1 of the 4 valid replies


def test_agreement_before_and_after_the_rule_refinement():
    # The model said check_overpayment; the first rule said pick_between_orders, the refined
    # rule says check_overpayment. So it is a disagreement before and an agreement after.
    explanations = pd.concat([EXPLANATIONS, pd.DataFrame([
        row("check_overpayment", "check_overpayment", "passed", "model",
            first_rule="pick_between_orders")])], ignore_index=True)
    quality = evaluate_explanations.quality_table(explanations)
    before = measure(quality, "suggested action agrees with review reason: first rule (before refinement)")
    after = measure(quality, "suggested action agrees with review reason: refined rule (after)")
    assert before[["part", "whole"]].tolist() == [2, 4]
    assert after[["part", "whole"]].tolist() == [3, 4]
    changed = measure(quality, "sample decisions whose rule action changed with the refinement")
    assert changed[["part", "whole"]].tolist() == [1, 7]



# --- Prompt versions on the same decisions ---------------------------------------------------

# A wallet payment ₹12.10 more than its order, and a bank payment equal to its order.
EVIDENCE_WALLET = ('{"payments":[{"id":"WLT1","channel":"wallet","paid_rs":"322.45"}],'
                   '"orders":[{"id":"ORD0000001","order_rs":"310.35"}],'
                   '"pairs":[{"payment":"WLT1","order":"ORD0000001","gap_rs":"12.10"}]}')
EVIDENCE_BANK = ('{"payments":[{"id":"S1","channel":"bank","paid_rs":"216.53"}],'
                 '"orders":[{"id":"ORD0000002","order_rs":"216.53"}],'
                 '"pairs":[{"payment":"S1","order":"ORD0000002","gap_rs":"0.00"}]}')


def version_rows(answers):
    """(rule, model action, guardrail result, source, model text, evidence, tokens) per decision."""
    return pd.DataFrame([{**row(rule, action, result, source), "model_explanation": text,
                          "evidence": evidence, "prompt_tokens": prompt, "completion_tokens": 100}
                         for rule, action, result, source, text, evidence, prompt in answers])


def test_version_comparison_counts_rejections_agreement_and_tokens_per_version():
    v1 = version_rows([
        ("confirm_match", "confirm_match", "passed", "model", "It is confirmed.", EVIDENCE_BANK, 500),
        ("check_overpayment", "check_overpayment", "passed", "model",
         "The bank narration shows the store.", EVIDENCE_WALLET, 600),
    ])
    v2 = version_rows([
        ("confirm_match", "confirm_match", "passed", "model", "Check the store first.", EVIDENCE_BANK, 700),
        ("check_overpayment", "pick_between_orders", "wrong_channel_vocabulary", "template",
         "The bank narration shows the store.", EVIDENCE_WALLET, 800),
    ])
    table = evaluate_explanations.version_comparison({"v1": v1, "v2": v2}).set_index("measure")
    assert table.loc["rejected: wrong channel vocabulary (v2 and v3 rule)"].tolist() == [0, 1]
    assert table.loc["model text breaking a v2 wording rule (checked on every version)"].tolist() == [2, 1]
    assert table.loc["suggested action agrees with the refined rule"].tolist() == [2, 1]
    assert table.loc["agreement with the refined rule, % of valid replies"].tolist() == [100.0, 50.0]
    assert table.loc["prompt tokens per decision (mean)"].tolist() == [550.0, 750.0]
    assert table.loc["total tokens"].tolist() == [1300, 1700]
    assert table.loc["shown from the model (passed every guardrail check)"].tolist() == [2, 1]


def test_version_comparison_counts_v3_rejections_and_stated_amounts():
    v2 = version_rows([
        # The example sentence: no amount, so it breaks a v3 rule (but no v2 rule).
        ("confirm_match", "confirm_match", "passed", "model",
         "The store cannot be verified from the narration; check it before confirming.", EVIDENCE_BANK, 700),
        # States the gap only, and says "narration" for a wallet payment.
        ("check_overpayment", "check_overpayment", "passed", "model",
         "The store matches the narration; the extra ₹12.10 needs checking.", EVIDENCE_WALLET, 700),
    ])
    v3 = version_rows([
        ("confirm_match", "confirm_match", "no_evidence_amount", "template",
         "Check the store before deciding.", EVIDENCE_BANK, 900),
        ("check_overpayment", "check_overpayment", "passed", "model",
         "Paid ₹322.45, ₹12.10 more than the order of ₹310.35; check the wallet record.", EVIDENCE_WALLET, 900),
    ])
    table = evaluate_explanations.version_comparison({"v2": v2, "v3": v3}).set_index("measure")
    assert table.loc["rejected: no amount from the evidence (v3 rule)"].tolist() == [0, 1]
    assert table.loc["model text breaking a v2 wording rule (checked on every version)"].tolist() == [0, 0]
    assert table.loc["model text breaking a v3 rule (checked on every version)"].tolist() == [2, 1]
    assert table.loc["model text stating an amount from the evidence"].tolist() == [1, 1]
    assert table.loc["model text stating payment amount, order amount and gap (if any)"].tolist() == [0, 1]
    assert table.loc["decisions with a gap between payment and order"].tolist() == [1, 1]
    assert table.loc["of those, model text stating the gap"].tolist() == [1, 1]
