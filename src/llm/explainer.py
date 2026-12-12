"""
explainer.py - a short plain-English explanation and a suggested next step for every review
decision, written by a language model and checked before it is shown.

A review decision is a group of payments in review_queue that share a possible order, so a
person decides them together (the grouping of sql/08_review_decisions.sql; each row of
sql/10_review_candidates.sql carries its decision_id).

The model is asked only about a stratified sample of decisions (src/llm/sample.py); every
other decision gets the template explanation, marked source = "template". For each
decision in the sample:
  1. Build an evidence packet from the database only: the payments, their possible orders,
     amounts, dates, review reasons, and for each payment-order pair the gap and whether the
     reference and the store match. All of that is worked out here in Python, so the model
     never calculates anything. Only the fields an explanation needs are sent.
  2. Ask the model for JSON: an explanation, a suggested action, and three true/false claims
     (reference_matches, store_matches, amount_matches).
  3. Guardrail: the model's answer is not shown if the reply is unusable, the explanation
     uses a number or ID that is not in the packet, a claim contradicts the packet, or the
     explanation is too long. A template built from the packet, and the action the review
     reason implies, are shown instead.
  4. Action guardrail (every prompt version): the suggested action is always the one the
     review reason implies, even when the model's text is shown. If the model suggested
     another action, the dashboard marks the row "model disagreed" (sql/13).

The model only writes text. It never changes a match, an amount or the review queue: the
only table this module writes is ai_explanations, which is also saved to
data/ai/ai_explanations.csv (src/llm/export_explanations.py) for the deployed dashboard.

Prompt versions: this run uses prompt v1 (SYSTEM_PROMPT_V1, never edited). Prompts v2 and v3
(SYSTEM_PROMPT_V2, SYSTEM_PROMPT_V3, also never edited once run) are used only by
src/llm/review_rerun.py, which writes each version to its own table (ai_explanations_v2,
ai_explanations_v3), so no version's results are ever overwritten by another's.

Run:  python -m src.llm.explainer
"""

import json
import time

import pandas as pd

from src import config, db
from src.llm import client, export_explanations
from src.llm.guardrail import (action_check, contradicted_claims, narration_words,
                               overconfident_phrases, unknown_ids_and_numbers, unstated_amounts,
                               wrong_channel_words)
from src.llm.sample import random_order, stratified_sample
from src.matching.exact import order_reference

ACTIONS = ["confirm_match", "pick_between_orders", "raise_short_payment_claim",
           "check_overpayment", "check_duplicate", "investigate_missing"]

# True/false facts the model must state; the guardrail checks each one against the packet.
CLAIMS = ["reference_matches", "store_matches", "amount_matches"]

# What each review reason means, in plain words (used in the prompt and the template).
REASON_WORDS = {
    "twin_pair": "more than one order fits store, amount and date",
    "possible_duplicate": "its only possible order also fits another payment",
    "narration_truncated": "the bank narration was cut off, so the store is not shown; amount and date fit",
    "amount_differs": "same store and date window, but the amount differs and there is no order reference",
}

# The answer must have this JSON shape. "strict" makes the API enforce it, including the
# list of allowed actions, so the model cannot invent a new action or leave out a claim.
ANSWER_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "review_explanation",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "explanation": {"type": "string"},
                "suggested_action": {"type": "string", "enum": ACTIONS},
                **{claim: {"type": "boolean"} for claim in CLAIMS},
            },
            "required": ["explanation", "suggested_action", *CLAIMS],
            "additionalProperties": False,
        },
    },
}

# Prompt version 1: wrote the 150-decision evaluation and the answers on the dashboard. It is
# never edited: its cached answers and every v1 result depend on this exact text
# (tests/test_llm_explainer.py checks its fingerprint).
SYSTEM_PROMPT_V1 = f"""You explain payment review cases for a finance team in India.
Input JSON: payments, possible orders, and pairs (each payment against each order, worked out
for you: gap_rs is paid minus order; paid is less, more or same; reference_matches;
store_matches). A null store means the bank narration did not show it.
Payment reasons: {"; ".join(f"{code} = {words}" for code, words in REASON_WORDS.items())}.

Return JSON with:
- explanation: at most 2 plain sentences, under {config.LLM_MAX_EXPLANATION_CHARS} characters: why a person must decide and what the evidence shows.
- suggested_action, one of: confirm_match (one payment, one order, same amount); pick_between_orders (more than one possible order); raise_short_payment_claim (one order, paid less); check_overpayment (one order, paid more: check for an overcharge or a wrong POS amount); check_duplicate (two payments, one order: charged twice?); investigate_missing (no payment seems to belong to the orders).
- reference_matches, store_matches, amount_matches: true if the evidence shows it for at least one pair, else false. Your explanation must agree with them.

Copy amounts, dates and IDs exactly as written in the input; never calculate, round or convert. Write amounts as ₹ then the number."""

# Prompt version 2, written after a person reviewed 20 v1 answers (docs/ai_explanation_review.md):
# 4 called a match "confirmed" although the store was unknown, and 1 described a wallet payment
# with bank words. v2 answers are saved apart from v1's (table ai_explanations_v2), and the
# guardrail adds wording rules for them (see explain_decision).
SYSTEM_PROMPT_V2 = f"""You explain payment review cases for a finance team in India. A person makes every decision: say what the evidence shows and what the reviewer must check.
Input JSON: payments, possible orders, and pairs (each payment against each order, worked out
for you: gap_rs is paid minus order; paid is less, more or same; reference_matches;
store_matches). A null store means the bank narration did not show it, so the store cannot be verified.
Each payment has a channel; name its record by channel: bank = the bank narration; gateway = the gateway record; wallet = the wallet record; swiggy or zomato = the platform record. Write "bank narration" only for a bank payment.
Payment reasons: {"; ".join(f"{code} = {words}" for code, words in REASON_WORDS.items())}.

Return JSON with:
- explanation: at most 2 plain sentences, under {config.LLM_MAX_EXPLANATION_CHARS} characters: why a person must decide, what the evidence shows, and what the reviewer must check. Never call a match "confirmed", "correct" or "linked", and do not use those words. Example: "the store cannot be verified from the narration; check it before confirming".
- suggested_action, one of: confirm_match (one payment, one order, same amount: the reviewer checks what is missing, then decides); pick_between_orders (more than one possible order); raise_short_payment_claim (one order, paid less); check_overpayment (paid more than every possible order, whether one or several: check for an overcharge or a wrong POS amount); check_duplicate (two payments, one order: charged twice?); investigate_missing (no payment seems to belong to the orders).
- reference_matches, store_matches, amount_matches: true if the evidence shows it for at least one pair, else false. Your explanation must agree with them.

Copy amounts, dates and IDs exactly as written in the input; never calculate, round or convert. Write amounts as ₹ then the number."""

# Prompt version 3, written after a person reviewed the same 20 decisions with v2
# (docs/ai_explanation_review_v2.md): one answer only repeated the prompt's example sentence,
# one said "narration" for a wallet payment, and most v2 answers left out the amounts. v3 is
# v2 plus three instructions: state the payment amount, the order amount and the gap; never
# "narration" for a non-bank payment; never copy example sentences. Saved apart from v1 and v2
# (table ai_explanations_v3), with two more guardrail rules (see explain_decision).
SYSTEM_PROMPT_V3 = f"""You explain payment review cases for a finance team in India. A person makes every decision: say what the evidence shows and what the reviewer must check.
Input JSON: payments, possible orders, and pairs (each payment against each order, worked out
for you: gap_rs is paid minus order; paid is less, more or same; reference_matches;
store_matches). A null store means the bank narration did not show it, so the store cannot be verified.
Each payment has a channel; name its record by channel: bank = the bank narration; gateway = the gateway record; wallet = the wallet record; swiggy or zomato = the platform record. Write "bank narration" only for a bank payment, and never use the word "narration" for a gateway, wallet, swiggy or zomato payment.
Payment reasons: {"; ".join(f"{code} = {words}" for code, words in REASON_WORDS.items())}.

Return JSON with:
- explanation: at most 2 plain sentences, under {config.LLM_MAX_EXPLANATION_CHARS} characters: why a person must decide, what the evidence shows, and what the reviewer must check. Always state the payment amount (paid_rs) and the order amount (order_rs) from the evidence, and the gap (gap_rs) with whether it was paid less or more, if there is a gap. Never call a match "confirmed", "correct" or "linked", and do not use those words. Example: "the store cannot be verified from the narration; check it before confirming". The example only shows the style: never copy it or any other sentence from these instructions; write about this decision's own evidence.
- suggested_action, one of: confirm_match (one payment, one order, same amount: the reviewer checks what is missing, then decides); pick_between_orders (more than one possible order); raise_short_payment_claim (one order, paid less); check_overpayment (paid more than every possible order, whether one or several: check for an overcharge or a wrong POS amount); check_duplicate (two payments, one order: charged twice?); investigate_missing (no payment seems to belong to the orders).
- reference_matches, store_matches, amount_matches: true if the evidence shows it for at least one pair, else false. Your explanation must agree with them.

Copy amounts, dates and IDs exactly as written in the input; never calculate, round or convert. Write amounts as ₹ then the number."""

PROMPTS = {"v1": SYSTEM_PROMPT_V1, "v2": SYSTEM_PROMPT_V2, "v3": SYSTEM_PROMPT_V3}


# ---------------------------------------------------------------------------
# 1. Evidence packets
# ---------------------------------------------------------------------------
def money(amount):
    """An amount as text with 2 decimals, so the model sees exactly what to copy."""
    return f"{amount:.2f}"


def paid_vs_order(gap):
    """A word for the sign of a gap (paid minus order), so the model does not compare numbers."""
    if gap < 0:
        return "less"
    if gap > 0:
        return "more"
    return "same"


def build_packet(rows):
    """The evidence for one decision, from its rows in sql/10 (one row per payment and order)."""
    payments = rows.drop_duplicates("settlement_id")
    orders = rows.drop_duplicates("possible_order_id").sort_values("possible_order_id")
    packet = {
        "decision_id": rows["decision_id"].iloc[0],   # for us only: not sent to the model
        "payment_count": len(payments),
        "order_count": len(orders),
        "payments": [],
        "orders": [],
        "pairs": [],
    }
    for p in payments.itertuples():
        packet["payments"].append({
            "id": p.settlement_id,
            "channel": p.channel,
            "store": None if pd.isna(p.payment_store_id) else p.payment_store_id,
            "paid_on": p.settlement_ts.strftime("%Y-%m-%d"),
            "paid_rs": money(p.settled_amount),
            "reason": p.sub_reason,
        })
    for o in orders.itertuples():
        packet["orders"].append({
            "id": o.possible_order_id,
            "store": o.order_store_id,
            "ordered_on": o.order_ts.strftime("%Y-%m-%d"),
            "order_rs": money(o.order_amount),
        })
    for r in rows.itertuples():
        packet["pairs"].append({
            "payment": r.settlement_id,
            "order": r.possible_order_id,
            "gap_rs": money(r.amount_gap_rs),
            "paid": paid_vs_order(round(r.amount_gap_rs, 2)),
            "reference_matches": bool(r.reference_matches),
            "store_matches": bool(pd.notna(r.payment_store_id)
                                  and r.payment_store_id == r.order_store_id),
        })
    return packet


def build_packets(cases):
    """One evidence packet per decision, in decision_id order."""
    cases = cases.sort_values(["decision_id", "settlement_id", "possible_order_id"])
    # Does the payment's reference name this order? The matcher's own pass-1 rule decides:
    # the reference field, else a complete order id at the end of the bank narration.
    references = pd.DataFrame({"reference": cases["payment_reference"].astype("string"),
                               "narration": cases["payment_narration"].astype("string")})
    names_order = order_reference(references).eq(cases["possible_order_id"])
    cases = cases.assign(reference_matches=names_order.fillna(False).astype(bool))
    return [build_packet(rows) for _, rows in cases.groupby("decision_id", sort=True)]


def evidence_text(packet):
    """The packet as the exact compact JSON the model reads (and the guardrail checks against)."""
    sent = {key: value for key, value in packet.items() if key != "decision_id"}
    return json.dumps(sent, ensure_ascii=False, separators=(",", ":"))


def evidence_claims(packet):
    """The true value of each claim: does it hold for at least one payment-order pair?"""
    pairs = packet["pairs"]
    return {
        "reference_matches": any(pair["reference_matches"] for pair in pairs),
        "store_matches": any(pair["store_matches"] for pair in pairs),
        "amount_matches": any(pair["paid"] == "same" for pair in pairs),
    }


def evidence_amounts(packet):
    """Every amount in the evidence, as values: what was paid, what was ordered, and each gap
    that is not zero, without its minus sign (so "₹12.10 more" or "less" can be checked)."""
    amounts = {float(p["paid_rs"]) for p in packet["payments"]}
    amounts |= {float(o["order_rs"]) for o in packet["orders"]}
    amounts |= {abs(float(pair["gap_rs"])) for pair in packet["pairs"]}
    amounts.discard(0.0)   # a zero gap ("same") is not an amount to state
    return amounts


# ---------------------------------------------------------------------------
# 2. The rule and the template (no model involved)
# ---------------------------------------------------------------------------
def rule_action(packet, refined=True):
    """The action the review reason implies, by a fixed rule.

    Used to score the model's suggestion, and shown when the model's answer is rejected.
    investigate_missing is never the rule's first step: it is what a reviewer does after
    check_overpayment rules out an overcharge and a wrong POS amount. The model may still
    choose it, and that is then counted as a disagreement.

    refined: the rule as changed after reviewing the model's disagreements. When every
    payment is more than every possible order, no order fits, so choosing between orders
    does not help: it is an overpayment question. refined=False gives the first rule
    (such a decision went to pick_between_orders), kept only so the evaluation can report
    agreement before and after the change.
    """
    reasons = {p["reason"] for p in packet["payments"]}
    if "possible_duplicate" in reasons:
        return "check_duplicate"             # two payments, one order: charged twice?
    if refined and all(pair["paid"] == "more" for pair in packet["pairs"]):
        return "check_overpayment"           # paid more than every possible order
    if packet["order_count"] > 1:
        return "pick_between_orders"         # e.g. twin_pair: a person must choose the order
    if "amount_differs" in reasons:
        if all(pair["paid"] == "less" for pair in packet["pairs"]):
            return "raise_short_payment_claim"
        return "check_overpayment"           # paid more: overcharged, wrong POS amount, or not its payment
    return "confirm_match"                   # narration_truncated: one order fits, confirm it


def template_explanation(packet):
    """A plain explanation built only from the packet, shown when the model's answer is not."""
    payments = ", ".join(f"{p['id']} (₹{p['paid_rs']} on {p['paid_on']})" for p in packet["payments"])
    orders = ", ".join(f"{o['id']} (₹{o['order_rs']})" for o in packet["orders"])
    notes = "; ".join(REASON_WORDS[reason] for reason in sorted({p["reason"] for p in packet["payments"]}))
    payment_word = "Payment" if packet["payment_count"] == 1 else "Payments"
    order_word = "order" if packet["order_count"] == 1 else "orders"
    return f"{payment_word} {payments} could belong to {order_word} {orders}. In review: {notes}."


# ---------------------------------------------------------------------------
# 3. Ask the model and check its answer
# ---------------------------------------------------------------------------
def parse_answer(text):
    """The model's answer as a dict (explanation, action, claims), or None if the reply is
    not the JSON we asked for."""
    try:
        answer = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(answer, dict):
        return None
    explanation = answer.get("explanation")
    action = answer.get("suggested_action")
    claims = {claim: answer.get(claim) for claim in CLAIMS}
    if not isinstance(explanation, str) or not explanation.strip() or action not in ACTIONS:
        return None
    if not all(isinstance(value, bool) for value in claims.values()):
        return None
    return {"explanation": explanation.strip(), "action": action, "claims": claims}


def explain_decision(packet, reply, prompt_version="v1"):
    """The ai_explanations row for one decision. reply is None if the model was unavailable.

    prompt_version: the prompt the reply answered. Each version keeps the checks of the one
    before and adds its own, so an older version's answers are checked exactly as they were:
      v1: numbers and IDs in the evidence, claims agree with it, not too long;
      v2: also no "confirmed", "is linked to" or "correct match", and "bank narration" only
          for bank payments;
      v3: also no "narration" at all for non-bank payments (wider than v2's rule), and at
          least one amount from the evidence.
    """
    evidence = evidence_text(packet)
    row = {
        "decision_id": packet["decision_id"],
        "settlement_ids": ", ".join(p["id"] for p in packet["payments"]),
        "review_reasons": ", ".join(sorted({p["reason"] for p in packet["payments"]})),
        "evidence": evidence,
        "rule_action": rule_action(packet),
        "first_rule_action": rule_action(packet, refined=False),   # before the refinement
        "model_explanation": None,
        "model_action": None,
        "model_claims": None,
        # What the reviewer sees: the template, unless the model's answer passes every check.
        "explanation": template_explanation(packet),
        "suggested_action": rule_action(packet),   # always the rule's (action guardrail)
        "source": "template",
        "guardrail_result": "model_unavailable",
        "rejected_items": None,
        "model": None,
        "from_cache": None,
        "api_attempts": None,
        "prompt_tokens": None,
        "completion_tokens": None,
        "api_seconds": None,
    }
    if reply is None:
        return row

    row.update(model=config.LLM_MODEL, from_cache=reply["from_cache"],
               api_attempts=reply["attempts"], prompt_tokens=reply["prompt_tokens"],
               completion_tokens=reply["completion_tokens"], api_seconds=reply["seconds"])
    answer = parse_answer(reply["text"])
    if answer is None:
        row["guardrail_result"] = "invalid_reply"
        return row

    explanation = answer["explanation"]
    row.update(model_explanation=explanation, model_action=answer["action"],
               model_claims=json.dumps(answer["claims"]))
    unknown = unknown_ids_and_numbers(explanation, evidence)
    wrong_claims = contradicted_claims(answer["claims"], evidence_claims(packet))
    version = int(prompt_version.lstrip("v"))   # "v3" -> 3
    channels = {p["channel"] for p in packet["payments"]}
    overconfident = overconfident_phrases(explanation) if version >= 2 else []
    if version >= 3:
        wrong_words = narration_words(explanation, channels)      # any "narration"
    elif version == 2:
        wrong_words = wrong_channel_words(explanation, channels)  # only "bank narration"
    else:
        wrong_words = []
    unstated = unstated_amounts(explanation, evidence_amounts(packet)) if version >= 3 else []
    if unknown:
        row.update(guardrail_result="unknown_number_or_id", rejected_items=", ".join(unknown))
    elif wrong_claims:
        row.update(guardrail_result="claim_contradicts_evidence",
                   rejected_items=", ".join(wrong_claims))
    elif overconfident:
        row.update(guardrail_result="overconfident_wording", rejected_items=", ".join(overconfident))
    elif wrong_words:
        row.update(guardrail_result="wrong_channel_vocabulary", rejected_items=", ".join(wrong_words))
    elif unstated:
        row.update(guardrail_result="no_evidence_amount", rejected_items=", ".join(unstated))
    elif len(explanation) > config.LLM_MAX_EXPLANATION_CHARS:
        row["guardrail_result"] = "too_long"
    else:
        # The model's text is shown, but not its action: the rule's action always wins
        # (action guardrail, every version). model_action keeps what the model suggested.
        row.update(explanation=explanation, source="model", guardrail_result="passed")
    return row


def explain_decisions(cases, decisions, call_model, prompt_version="v1"):
    """One ai_explanations row per decision, sorted by decision_id.

    cases: the rows of sql/10_review_candidates.sql. decisions: one row per decision with
    tier, channels, stratum and in_sample (from sample.stratified_sample). Only decisions in
    the sample are sent to the model, in the sample's fixed random order. call_model:
    client.call_model, or a fake one in tests. prompt_version: "v1" (the main run), "v2" or
    "v3" (src/llm/review_rerun.py).
    """
    info = decisions.set_index("decision_id")
    packets = {packet["decision_id"]: packet for packet in build_packets(cases)}
    rows = []
    model_available = True
    for decision_id in random_order(packets, config.LLM_SEED):
        packet = packets[decision_id]
        decision = info.loc[decision_id]
        reply = None
        failure = None
        if decision["in_sample"] and model_available:
            try:
                reply = call_model(PROMPTS[prompt_version], evidence_text(packet), ANSWER_FORMAT)
            except client.ModelUnavailable as error:
                print(f"  Model unavailable ({error}). The remaining decisions get templates.")
                model_available = False
                failure = error
        row = explain_decision(packet, reply, prompt_version)
        if not decision["in_sample"]:
            row["guardrail_result"] = "not_in_sample"   # the model was not asked
        if failure is not None:
            # The failed requests were still sent, so they count in the cost.
            row.update(from_cache=False, api_attempts=failure.attempts,
                       api_seconds=failure.seconds)
        row.update(tier=decision["tier"], channels=decision["channels"],
                   stratum=decision["stratum"], in_sample=bool(decision["in_sample"]))
        rows.append(row)
    explanations = pd.DataFrame(rows).sort_values("decision_id", ignore_index=True)
    # Nullable types, so "no reply" is stored as NULL rather than as a number.
    return explanations.astype({"from_cache": "boolean", "api_attempts": "Int64",
                                "prompt_tokens": "Int64", "completion_tokens": "Int64",
                                "api_seconds": "Float64"})


def print_summary(explanations, run_seconds):
    from_api = explanations[explanations["from_cache"].isin([False])]   # sent to the API this run
    from_cache = explanations[explanations["from_cache"].isin([True])]
    print()
    print(f"Explained {len(explanations):,} review decisions in {run_seconds:,.1f} s "
          f"({explanations['in_sample'].sum():,} in the sample sent to the model).")
    print(f"  Shown from the model:    {(explanations['source'] == 'model').sum():,}")
    print(f"  Shown from the template: {(explanations['source'] == 'template').sum():,}")
    for result, count in explanations["guardrail_result"].value_counts().items():
        print(f"    guardrail result {result}: {count:,}")
    disagreed = sum(action_check(row.model_action, row.rule_action, row.source) is not None
                    for row in explanations.itertuples())
    print(f"  Shown from the model, but its action differs from the rule's: {disagreed:,} "
          "(the rule's action is shown; the dashboard marks the row)")
    print(f"  API requests this run:   {from_api['api_attempts'].sum():,} "
          f"(answers taken from the cache: {len(from_cache):,})")
    print("Saved to table ai_explanations. Evaluate with: python -m src.llm.evaluate_explanations")


def main():
    start = time.perf_counter()
    con = db.connect(config.DB_PATH, read_only=True)
    cases = db.query_sql_file(con, "10_review_candidates.sql")
    decisions = db.query_sql_file(con, "14_review_decision_list.sql")
    con.close()   # closed while the model works, so the dashboard can still open the database

    decisions = stratified_sample(decisions, config.LLM_SAMPLE_SIZE, config.LLM_SEED)
    explanations = explain_decisions(cases, decisions, client.call_model)

    con = db.connect(config.DB_PATH)
    db.run_sql_file(con, "12_create_ai_explanations.sql")
    db.load_table(con, "ai_explanations", explanations)
    con.close()
    print_summary(explanations, time.perf_counter() - start)
    export_explanations.main()   # keep the committed file the deployed dashboard loads in step


if __name__ == "__main__":
    main()
