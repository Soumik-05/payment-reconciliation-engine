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
