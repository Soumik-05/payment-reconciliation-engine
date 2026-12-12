"""Tests for the explainer (src/llm/explainer.py), with a fake model: no API calls are made."""

import json

import pandas as pd

from src.llm import client, explainer
from src.llm.guardrail import unknown_ids_and_numbers


def case(decision, settlement, order, paid, order_amount, sub_reason, store="STORE01",
         paid_on="2026-01-06", ordered_at="2026-01-05 10:00", reference=None, narration=None):
    """One row as sql/10_review_candidates.sql returns it: a payment and one possible order."""
    return {"decision_id": decision, "settlement_id": settlement, "channel": "gateway",
            "reason": "ambiguous", "sub_reason": sub_reason, "payment_store_id": store,
            "settlement_ts": pd.Timestamp(paid_on), "settled_amount": paid,
            "possible_order_id": order, "order_store_id": "STORE01",
            "order_ts": pd.Timestamp(ordered_at), "order_amount": order_amount,
            "payment_method": "UPI", "amount_gap_rs": round(paid - order_amount, 2),
            "candidate_count": 1, "detail": f"note for {sub_reason}",
            "payment_reference": reference, "payment_narration": narration}


def make_cases(rows):
    return pd.DataFrame(rows)


SHORT_PAID = make_cases([case("GW1", "GW1", "ORD0000001", 240.00, 250.00, "amount_differs")])


def decisions_for(cases, sampled=None):
    """One row per decision, as sample.stratified_sample returns it. sampled: the decision ids
    in the sample (default: all of them)."""
    ids = sorted(cases["decision_id"].unique())
    sampled = ids if sampled is None else sampled
    return pd.DataFrame({"decision_id": ids, "tier": "3 money question", "channels": "gateway",
                         "stratum": "3 money question | gateway | test",
                         "in_sample": [d in sampled for d in ids]})


# The true claims for SHORT_PAID: no reference, same store, amounts differ.
SHORT_PAID_CLAIMS = {"reference_matches": False, "store_matches": True, "amount_matches": False}


def fake_model(explanation, action, claims=None):
    """A fake call_model that always gives the same answer and records each call."""
    calls = []
    claims = SHORT_PAID_CLAIMS if claims is None else claims

    def call_model(system_prompt, user_message, answer_format):
        calls.append(user_message)
        text = json.dumps({"explanation": explanation, "suggested_action": action, **claims})
        return {"text": text, "prompt_tokens": 500, "completion_tokens": 90,
                "attempts": 1, "seconds": 0.5, "from_cache": False}
    call_model.calls = calls
    return call_model


def test_packet_holds_worked_out_gap_and_days():
    packet = explainer.build_packets(SHORT_PAID)[0]
    assert packet["payments"][0]["paid_rs"] == "240.00"
    assert packet["pairs"][0] == {"payment": "GW1", "order": "ORD0000001", "gap_rs": "-10.00",
                                  "paid": "less", "reference_matches": False,
                                  "store_matches": True}
    assert "decision_id" not in json.loads(explainer.evidence_text(packet))   # not sent


def test_payments_sharing_an_order_are_one_decision():
    cases = make_cases([
        case("GW1", "GW1", "ORD0000001", 250.00, 250.00, "possible_duplicate"),
        case("GW1", "GW2", "ORD0000001", 250.00, 250.00, "possible_duplicate"),
        case("GW3", "GW3", "ORD0000009", 99.00, 99.00, "narration_truncated"),
    ])
    packets = explainer.build_packets(cases)
    assert [p["decision_id"] for p in packets] == ["GW1", "GW3"]
    assert packets[0]["payment_count"] == 2 and packets[0]["order_count"] == 1


def test_rule_action_follows_the_review_reason():
    def action(rows):
        return explainer.rule_action(explainer.build_packets(make_cases(rows))[0])
    assert action([case("D", "P1", "ORD1", 250.0, 250.0, "narration_truncated")]) == "confirm_match"
    assert action([case("D", "P1", "ORD1", 240.0, 250.0, "amount_differs")]) == "raise_short_payment_claim"
    assert action([case("D", "P1", "ORD1", 260.0, 250.0, "amount_differs")]) == "check_overpayment"
    assert action([case("D", "P1", "ORD1", 250.0, 250.0, "possible_duplicate"),
                   case("D", "P2", "ORD1", 250.0, 250.0, "possible_duplicate")]) == "check_duplicate"
    assert action([case("D", "P1", "ORD1", 250.0, 250.0, "twin_pair"),
                   case("D", "P1", "ORD2", 250.0, 250.0, "twin_pair")]) == "pick_between_orders"


def test_payment_more_than_every_order_is_an_overpayment():
    # Like GW000036024: paid 985.74, possible orders 876.65 and 858.99. No order fits.
    packet = explainer.build_packets(make_cases([
        case("D", "P1", "ORD1", 985.74, 876.65, "amount_differs"),
        case("D", "P1", "ORD2", 985.74, 858.99, "amount_differs")]))[0]
    assert explainer.rule_action(packet) == "check_overpayment"
    assert explainer.rule_action(packet, refined=False) == "pick_between_orders"   # first rule


def test_one_exact_pair_keeps_pick_between_orders():
    # Like GW000037356: the gateway payment is more than every order, but a bank payment
    # matches one order exactly, so not every pair is paid more.
    packet = explainer.build_packets(make_cases([
        case("D", "GW1", "ORD1", 294.53, 291.62, "amount_differs"),
        case("D", "GW1", "ORD2", 294.53, 282.37, "amount_differs"),
        case("D", "S1", "ORD1", 291.62, 291.62, "narration_truncated")]))[0]
    assert explainer.rule_action(packet) == "pick_between_orders"


def test_answer_using_only_evidence_is_shown():
    model = fake_model("Payment GW1 of ₹240.00 is ₹10.00 less than order ORD0000001.",
                       "raise_short_payment_claim")
    row = explainer.explain_decisions(SHORT_PAID, decisions_for(SHORT_PAID), model).iloc[0]
    assert row["source"] == "model"
    assert row["guardrail_result"] == "passed"
    assert row["suggested_action"] == "raise_short_payment_claim"
    assert row["explanation"].startswith("Payment GW1 of ₹240.00")


def test_made_up_number_falls_back_to_template_and_rule_action():
    model = fake_model("Payment GW1 of ₹240.00 is ₹12.50 short of ORD0000001.", "confirm_match")
    row = explainer.explain_decisions(SHORT_PAID, decisions_for(SHORT_PAID), model).iloc[0]
    assert row["source"] == "template"
    assert row["guardrail_result"] == "unknown_number_or_id"
    assert row["rejected_items"] == "12.5"
    assert row["explanation"] == explainer.template_explanation(explainer.build_packets(SHORT_PAID)[0])
    assert row["suggested_action"] == "raise_short_payment_claim"   # the rule's, not the model's
    assert row["model_action"] == "confirm_match"                   # kept for the evaluation


def test_reply_that_is_not_json_falls_back_to_template():
    def broken_model(system_prompt, user_message, answer_format):
        return {"text": "Sure! Here is the answer", "prompt_tokens": 1, "completion_tokens": 1,
                "attempts": 1, "seconds": 0.1, "from_cache": False}
    row = explainer.explain_decisions(SHORT_PAID, decisions_for(SHORT_PAID), broken_model).iloc[0]
    assert row["guardrail_result"] == "invalid_reply"
    assert row["source"] == "template"


def test_too_long_explanation_falls_back_to_template():
    model = fake_model("Payment GW1 is short. " * 40, "raise_short_payment_claim")
    row = explainer.explain_decisions(SHORT_PAID, decisions_for(SHORT_PAID), model).iloc[0]
    assert row["guardrail_result"] == "too_long"
    assert row["source"] == "template"


def test_model_unavailable_stops_further_calls():
    cases = make_cases([case(f"GW{i}", f"GW{i}", f"ORD000000{i}", 250.0, 250.0,
                             "narration_truncated") for i in range(1, 4)])
    calls = []

    def down_model(system_prompt, user_message, answer_format):
        calls.append(user_message)
        raise client.ModelUnavailable("network down", attempts=6)
    explanations = explainer.explain_decisions(cases, decisions_for(cases), down_model)
    assert len(calls) == 1                                   # tried once, then stopped
    assert explanations["api_attempts"].sum() == 6           # the failed requests still count
    assert (explanations["guardrail_result"] == "model_unavailable").all()
    assert (explanations["source"] == "template").all()


def test_explainer_never_changes_the_review_cases():
    cases = make_cases([case("GW1", "GW1", "ORD0000001", 240.00, 250.00, "amount_differs")])
    before = cases.copy()
    explainer.explain_decisions(cases, decisions_for(cases),
                                fake_model("Payment GW1 is short.", "confirm_match"))
    pd.testing.assert_frame_equal(cases, before)


def test_template_always_passes_the_guardrail():
    # The fallback must never be rejected itself: it only uses values from the packet.
    cases = make_cases([
        case("GW1", "GW1", "ORD0000001", 799.39, 799.39, "twin_pair"),
        case("GW1", "GW1", "ORD0000002", 799.39, 799.39, "twin_pair"),
        case("S1", "S1", "ORD0000003", 1560.59, 1560.59, "narration_truncated", store=None),
    ])
    for packet in explainer.build_packets(cases):
        template = explainer.template_explanation(packet)
        assert unknown_ids_and_numbers(template, explainer.evidence_text(packet)) == []


def test_only_sample_decisions_are_sent_to_the_model():
    cases = make_cases([case(f"GW{i}", f"GW{i}", f"ORD000000{i}", 250.0, 250.0,
                             "narration_truncated") for i in range(1, 4)])
    model = fake_model("Payment GW2 fits order ORD0000002.", "confirm_match",
                       {"reference_matches": False, "store_matches": True, "amount_matches": True})
    explanations = explainer.explain_decisions(cases, decisions_for(cases, sampled=["GW2"]), model)
    assert len(model.calls) == 1                             # only GW2 was asked about
    outside = explanations[explanations["decision_id"] != "GW2"]
    assert (outside["guardrail_result"] == "not_in_sample").all()
    assert (outside["source"] == "template").all()
    assert outside["api_attempts"].isna().all()              # no cost outside the sample
    inside = explanations[explanations["decision_id"] == "GW2"].iloc[0]
    assert inside["source"] == "model" and bool(inside["in_sample"])


def test_claims_are_worked_out_from_the_evidence():
    # The bank narration ends with a complete order id, so (pass-1 rule) the reference matches.
    # The bank shows no store, so the store cannot match.
    cases = make_cases([case("S1", "S1", "ORD0000003", 99.00, 99.00, "narration_truncated",
                             store=None, narration="UPI/123456789012/ORD0000003")])
    packet = explainer.build_packets(cases)[0]
    assert explainer.evidence_claims(packet) == {
        "reference_matches": True, "store_matches": False, "amount_matches": True}


# GW000010902 from the real queue: the payment is ₹93.05 more than its only possible order,
# with the same store and no order reference. The model wrote that the reference matched.
GW000010902 = make_cases([case("GW000010902", "GW000010902", "ORD0024137", 1328.03, 1234.98,
                               "amount_differs", store="STORE08", paid_on="2026-02-14",
                               ordered_at="2026-02-13 16:35")])
GW000010902["order_store_id"] = "STORE08"
GW000010902_TEXT = ("The payment ₹1328.03 matches the order's store, date window and reference, "
                    "but it is ₹93.05 higher than the order amount ₹1234.98.")


def test_claim_that_contradicts_the_evidence_is_rejected():
    # Every number and ID is in the evidence, so only the claim check can catch this.
    model = fake_model(GW000010902_TEXT, "check_overpayment",
                       {"reference_matches": True, "store_matches": True, "amount_matches": False})
    row = explainer.explain_decisions(GW000010902, decisions_for(GW000010902), model).iloc[0]
    assert unknown_ids_and_numbers(GW000010902_TEXT, row["evidence"]) == []
    assert row["guardrail_result"] == "claim_contradicts_evidence"
    assert row["rejected_items"] == "reference_matches=true (evidence: false)"
    assert row["source"] == "template"
    assert row["suggested_action"] == "check_overpayment"          # the rule's action


def test_true_claims_let_the_same_case_through():
    model = fake_model("Payment GW000010902 of ₹1328.03 is ₹93.05 more than order ORD0024137 "
                       "at the same store, and it has no order reference.", "check_overpayment",
                       {"reference_matches": False, "store_matches": True, "amount_matches": False})
    row = explainer.explain_decisions(GW000010902, decisions_for(GW000010902), model).iloc[0]
    assert row["guardrail_result"] == "passed"
    assert row["source"] == "model"


def test_reply_without_claims_is_invalid():
    def no_claims_model(system_prompt, user_message, answer_format):
        text = json.dumps({"explanation": "Payment GW1 is short.",
                           "suggested_action": "raise_short_payment_claim"})
        return {"text": text, "prompt_tokens": 1, "completion_tokens": 1,
                "attempts": 1, "seconds": 0.1, "from_cache": False}
    row = explainer.explain_decisions(SHORT_PAID, decisions_for(SHORT_PAID), no_claims_model).iloc[0]
    assert row["guardrail_result"] == "invalid_reply"


# --- Prompt versions ---------------------------------------------------------------------------

def test_v1_prompt_text_never_changes():
    # v1's cached answers and every v1 result depend on this exact text. Change v2 instead.
    import hashlib
    fingerprint = hashlib.sha256(explainer.SYSTEM_PROMPT_V1.encode("utf-8")).hexdigest()[:16]
    assert fingerprint == "e2a01bff7da1337c"


def test_v2_prompt_holds_the_new_instructions():
    prompt = explainer.SYSTEM_PROMPT_V2
    assert '"bank narration" only for a bank payment' in prompt
    assert "paid more than every possible order" in prompt
    assert 'Never call a match "confirmed", "correct" or "linked"' in prompt
    assert explainer.PROMPTS == {"v1": explainer.SYSTEM_PROMPT_V1, "v2": explainer.SYSTEM_PROMPT_V2,
                                 "v3": explainer.SYSTEM_PROMPT_V3}


def test_each_version_sends_its_own_prompt():
    sent = []

    def recording_model(system_prompt, user_message, answer_format):
        sent.append(system_prompt)
        return fake_model("Payment GW1 is short.", "raise_short_payment_claim")(
            system_prompt, user_message, answer_format)

    explainer.explain_decisions(SHORT_PAID, decisions_for(SHORT_PAID), recording_model)
    explainer.explain_decisions(SHORT_PAID, decisions_for(SHORT_PAID), recording_model, "v2")
    explainer.explain_decisions(SHORT_PAID, decisions_for(SHORT_PAID), recording_model, "v3")
    assert sent == [explainer.SYSTEM_PROMPT_V1, explainer.SYSTEM_PROMPT_V2, explainer.SYSTEM_PROMPT_V3]


# The 5 answers marked "no" in the v1 human review (docs/ai_explanation_review.md, rows 7, 8, 9,
# 13 and 20), with their real evidence. Every number and ID in them is in the evidence and every
# claim is true, so v1's guardrail let them through; the v2 wording rules must reject them.
def review_case(payment, channel, store, paid, paid_on, order, order_store, order_amount,
                ordered_on, sub_reason):
    row = case(payment, payment, order, paid, order_amount, sub_reason, store=store,
               paid_on=paid_on, ordered_at=f"{ordered_on} 12:00")
    row.update(channel=channel, order_store_id=order_store)
    return make_cases([row])


TRUNCATED_CLAIMS = {"reference_matches": False, "store_matches": False, "amount_matches": True}
MARKED_NO_IN_V1_REVIEW = [
    # (review row, cases, v1 explanation, action, claims, v2 guardrail result, rejected items)
    (7, review_case("S000003087", "bank", None, 1467.79, "2026-02-02", "ORD0018074", "STORE07",
                    1467.79, "2026-02-02", "narration_truncated"),
     "The payment S000003087 matches order ORD0018074 in amount and date, but the bank narration "
     "was truncated so the store name is missing. The evidence shows a perfect amount match, so "
     "the payment should be confirmed as correct.",
     "confirm_match", TRUNCATED_CLAIMS, "overconfident_wording", "confirmed"),
    (8, review_case("S000003410", "bank", None, 216.53, "2026-02-06", "ORD0019944", "STORE25",
                    216.53, "2026-02-06", "narration_truncated"),
     "The payment of ₹216.53 on 2026-02-06 matches the order amount and date, but the bank "
     "narration was truncated so the store name is missing. The evidence shows a perfect amount "
     "match, so the payment should be confirmed as matching the order.",
     "confirm_match", TRUNCATED_CLAIMS, "overconfident_wording", "confirmed"),
    (9, review_case("S000005049", "bank", None, 1176.78, "2026-02-23", "ORD0029686", "STORE10",
                    1176.78, "2026-02-23", "narration_truncated"),
     "The payment ₹1176.78 on 2026-02-23 matches the order amount and date, but the bank "
     "narration was truncated so the store name is missing. The evidence shows a perfect amount "
     "match, so the payment can be confirmed as matching the order.",
     "confirm_match", TRUNCATED_CLAIMS, "overconfident_wording", "confirmed"),
    (13, review_case("S000007824", "bank", None, 1159.14, "2026-03-25", "ORD0046152", "STORE11",
                     1159.14, "2026-03-25", "narration_truncated"),
     "The payment ₹1159.14 on 2026-03-25 matches the order ₹1159.14 on the same date, but the bank "
     "narration was truncated so the store name is missing. The evidence shows a perfect amount "
     "match, so the payment can be confirmed as the correct order.",
     "confirm_match", TRUNCATED_CLAIMS, "overconfident_wording", "confirmed"),
    (20, review_case("WLT000005877", "wallet", "STORE13", 322.45, "2026-05-29", "ORD0081397",
                     "STORE13", 310.35, "2026-05-28", "amount_differs"),
     "The payment of ₹322.45 was made to STORE13 on 2026-05-29, but the order amount was ₹310.35, "
     "so the payment exceeds the order by ₹12.10. The bank narration shows the store but no "
     "reference, indicating a possible overcharge or wrong POS amount.",
     "check_overpayment", {"reference_matches": False, "store_matches": True, "amount_matches": False},
     "wrong_channel_vocabulary", "bank narration (channel: wallet)"),
]


def test_v1_review_rows_marked_no_are_rejected_by_v2_and_shown_as_template():
    for number, cases, text, action, claims, result, items in MARKED_NO_IN_V1_REVIEW:
        model = fake_model(text, action, claims)
        v2 = explainer.explain_decisions(cases, decisions_for(cases), model, "v2").iloc[0]
        assert (number, v2["guardrail_result"], v2["rejected_items"]) == (number, result, items)
        assert v2["source"] == "template"                                  # the fallback
        assert v2["explanation"] == explainer.template_explanation(
            explainer.build_packets(cases)[0])
        assert v2["model_explanation"] == text                             # kept for review


def test_v1_review_rows_marked_no_still_pass_the_v1_guardrail():
    # The v1 checks are unchanged: these answers passed then and pass now. Only v2 adds rules.
    for number, cases, text, action, claims, _, _ in MARKED_NO_IN_V1_REVIEW:
        v1 = explainer.explain_decisions(cases, decisions_for(cases), fake_model(text, action, claims)).iloc[0]
        assert (number, v1["guardrail_result"]) == (number, "passed")


def test_v2_answer_that_says_what_to_check_is_shown():
    cases = MARKED_NO_IN_V1_REVIEW[0][1]
    text = ("Payment S000003087 has the same amount and date as order ORD0018074, but the bank "
            "narration was truncated, so the store cannot be verified; check it before confirming.")
    row = explainer.explain_decisions(cases, decisions_for(cases),
                                      fake_model(text, "confirm_match", TRUNCATED_CLAIMS), "v2").iloc[0]
    assert row["guardrail_result"] == "passed"
    assert row["source"] == "model"


# --- Prompt v3 ---------------------------------------------------------------------------------

def test_v2_prompt_text_never_changes():
    # v2's cached answers and every v2 result depend on this exact text. Change v3 instead.
    import hashlib
    fingerprint = hashlib.sha256(explainer.SYSTEM_PROMPT_V2.encode("utf-8")).hexdigest()[:16]
    assert fingerprint == "051472b5febb0099"


def test_v3_keeps_every_v2_instruction():
    # v3 = v2 plus: every sentence of v2 is still in v3 (two are extended, so without the full stop).
    for line in explainer.SYSTEM_PROMPT_V2.splitlines():
        for sentence in line.split(". "):
            assert sentence.rstrip(".") in explainer.SYSTEM_PROMPT_V3, sentence


def test_v3_prompt_holds_the_new_instructions():
    prompt = explainer.SYSTEM_PROMPT_V3
    assert "Always state the payment amount (paid_rs) and the order amount (order_rs)" in prompt
    assert "the gap (gap_rs) with whether it was paid less or more, if there is a gap" in prompt
    assert 'never use the word "narration" for a gateway, wallet, swiggy or zomato payment' in prompt
    assert "never copy it or any other sentence from these instructions" in prompt


def test_evidence_amounts_are_paid_ordered_and_non_zero_gaps():
    overpaid = review_case("WLT1", "wallet", "STORE13", 322.45, "2026-05-29", "ORD0000001",
                           "STORE13", 310.35, "2026-05-28", "amount_differs")
    assert explainer.evidence_amounts(explainer.build_packets(overpaid)[0]) == {322.45, 310.35, 12.10}
    exact = review_case("S1", "bank", None, 216.53, "2026-02-06", "ORD0000001", "STORE25",
                        216.53, "2026-02-06", "narration_truncated")
    assert explainer.evidence_amounts(explainer.build_packets(exact)[0]) == {216.53}   # gap 0.00 left out


# The 2 answers marked "no" in the v2 human review (docs/ai_explanation_review_v2.md, rows 8
# and 20), word for word, with their real evidence. Both passed every v2 check.
MARKED_NO_IN_V2_REVIEW = [
    # (review row, cases, v2 explanation, action, claims, v3 guardrail result, rejected items)
    (8, review_case("S000003410", "bank", None, 216.53, "2026-02-06", "ORD0019944", "STORE25",
                    216.53, "2026-02-06", "narration_truncated"),
     "The store cannot be verified from the narration; check it before confirming.",
     "confirm_match", TRUNCATED_CLAIMS, "no_evidence_amount", "none of ₹216.53"),
    (20, review_case("WLT000005877", "wallet", "STORE13", 322.45, "2026-05-29", "ORD0081397",
                     "STORE13", 310.35, "2026-05-28", "amount_differs"),
     "The wallet payment shows a higher amount than the order and the store matches the "
     "narration, but the reference does not. Verify if the extra ₹12.10 is a legitimate "
     "surcharge or a mis‑recorded amount.",
     "check_overpayment", {"reference_matches": False, "store_matches": True, "amount_matches": False},
     "wrong_channel_vocabulary", "narration (channel: wallet)"),
]


def test_v2_review_rows_marked_no_are_rejected_by_v3_and_shown_as_template():
    for number, cases, text, action, claims, result, items in MARKED_NO_IN_V2_REVIEW:
        v3 = explainer.explain_decisions(cases, decisions_for(cases),
                                         fake_model(text, action, claims), "v3").iloc[0]
        assert (number, v3["guardrail_result"], v3["rejected_items"]) == (number, result, items)
        assert v3["source"] == "template"                                  # the fallback
        assert v3["explanation"] == explainer.template_explanation(explainer.build_packets(cases)[0])
        assert v3["model_explanation"] == text                             # kept for review


def test_v2_review_rows_marked_no_still_pass_the_v2_guardrail():
    # v2's checks are unchanged: these answers passed then and pass now. Only v3 adds rules.
    for number, cases, text, action, claims, _, _ in MARKED_NO_IN_V2_REVIEW:
        v2 = explainer.explain_decisions(cases, decisions_for(cases),
                                         fake_model(text, action, claims), "v2").iloc[0]
        assert (number, v2["guardrail_result"]) == (number, "passed")


def test_v3_keeps_the_v2_wording_rules():
    # The v1 answers v2 rejected are still rejected by v3, for the same kind of reason.
    for number, cases, text, action, claims, result, _ in MARKED_NO_IN_V1_REVIEW:
        v3 = explainer.explain_decisions(cases, decisions_for(cases),
                                         fake_model(text, action, claims), "v3").iloc[0]
        assert (number, v3["guardrail_result"], v3["source"]) == (number, result, "template")


def test_v3_answer_with_amounts_and_the_channel_s_own_record_is_shown():
    cases = MARKED_NO_IN_V2_REVIEW[1][1]
    text = ("Wallet payment WLT000005877 of ₹322.45 is ₹12.10 more than order ORD0081397 of "
            "₹310.35, and the wallet record shows STORE13 but no reference; check for an "
            "overcharge or a wrong POS amount before deciding.")
    row = explainer.explain_decisions(cases, decisions_for(cases),
                                      fake_model(text, "check_overpayment", MARKED_NO_IN_V2_REVIEW[1][4]),
                                      "v3").iloc[0]
    assert (row["guardrail_result"], row["source"]) == ("passed", "model")


# --- Action guardrail (every prompt version) -----------------------------------------------

def held_out_row_9():
    """Held-out review row 9 (S000005127): two bank payments of ₹493.23, both possible for two
    orders of ₹493.23 at STORE07, narrations truncated. A pairing case: the rule says
    pick_between_orders."""
    rows = []
    for payment in ("S000005127", "S000005135"):
        for order in ("ORD0030144", "ORD0030177"):
            row = case("S000005127", payment, order, 493.23, 493.23, "narration_truncated",
                       store=None, paid_on="2026-02-24", ordered_at="2026-02-24 12:00")
            row.update(channel="bank", order_store_id="STORE07", candidate_count=2)
            rows.append(row)
    return make_cases(rows)


HELD_OUT_ROW_9_TEXT = ("Both payments of ₹493.23 match orders of ₹493.23 with no gap; the store is "
                       "not shown in the narration, so it cannot be verified. The reviewer must "
                       "check whether these are duplicate charges for the same order or separate "
                       "orders.")


def test_held_out_row_9_shows_the_rule_action_for_every_prompt_version():
    # The text passes every fact check (amounts, IDs and claims are right), so it is shown,
    # but the model's check_duplicate is never the suggested action: the rule's action wins.
    cases = held_out_row_9()
    for version in explainer.PROMPTS:
        model = fake_model(HELD_OUT_ROW_9_TEXT, "check_duplicate", TRUNCATED_CLAIMS)
        row = explainer.explain_decisions(cases, decisions_for(cases), model, version).iloc[0]
        assert (version, row["guardrail_result"], row["source"]) == (version, "passed", "model")
        assert row["explanation"] == HELD_OUT_ROW_9_TEXT            # the text stays visible
        assert row["model_action"] == "check_duplicate"             # kept, for the flag
        assert row["rule_action"] == "pick_between_orders"
        assert row["suggested_action"] == "pick_between_orders"     # the rule's action wins


def test_dashboard_query_shows_the_rule_action_and_flags_the_disagreement(tmp_path):
    # The saved v1 answers were made before the action guardrail, so a saved row can still
    # hold the model's action in suggested_action. sql/13 (what the dashboard reads) must
    # show the rule's action anyway and mark the row "model disagreed".
    from src import db
    row_9_cases = held_out_row_9()
    disagreeing = explainer.explain_decisions(
        row_9_cases, decisions_for(row_9_cases),
        fake_model(HELD_OUT_ROW_9_TEXT, "check_duplicate", TRUNCATED_CLAIMS))
    agreeing = explainer.explain_decisions(
        SHORT_PAID, decisions_for(SHORT_PAID),
        fake_model("Payment GW1 of ₹240.00 is ₹10.00 less than order ORD0000001.",
                   "raise_short_payment_claim"))
    # A different action, but a made-up amount: rejected, so the template is shown.
    rejected_cases = make_cases([case("GW2", "GW2", "ORD0000002", 240.00, 250.00, "amount_differs")])
    rejected = explainer.explain_decisions(
        rejected_cases, decisions_for(rejected_cases),
        fake_model("Payment GW2 of ₹999.00 is more than the order.", "check_overpayment"))
    saved = pd.concat([disagreeing.assign(suggested_action="check_duplicate"), agreeing, rejected],
                      ignore_index=True)

    con = db.connect(tmp_path / "check.duckdb")
    db.run_sql_file(con, "12_create_ai_explanations.sql")
    db.load_table(con, "ai_explanations", saved)
    shown = db.query_sql_file(con, "13_ai_explanations.sql").set_index("decision_id")
    con.close()

    row_9 = shown.loc["S000005127"]
    assert row_9["suggested_action"] == "pick_between_orders"
    assert row_9["action_check"] == "model disagreed"
    assert (row_9["ai_explanation"], row_9["explanation_source"]) == (HELD_OUT_ROW_9_TEXT, "model")
    assert shown.loc["GW1", "suggested_action"] == "raise_short_payment_claim"
    assert pd.isna(shown.loc["GW1", "action_check"])                 # agreed: no flag
    assert shown.loc["GW2", "explanation_source"] == "template"       # rejected by a fact check
    assert shown.loc["GW2", "suggested_action"] == "raise_short_payment_claim"
    assert pd.isna(shown.loc["GW2", "action_check"])                 # template follows the rule
