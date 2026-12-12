"""Tests for the guardrail (src/llm/guardrail.py): no number or ID that is not in the evidence,
no true/false claim that contradicts it, and (prompt v2) the wording rules."""

from src.llm.guardrail import (contradicted_claims, ids_and_numbers, overconfident_phrases,
                               unknown_ids_and_numbers, wrong_channel_words)

EVIDENCE = ('{"settlement_id": "GW000000189", "store_id": "STORE09", "paid_on": "2026-01-02", '
            '"paid_rs": "1551.60", "order_id": "ORD0000406", "gap_rs": "-7.82", "days_to_settle": 1}')


def test_digits_inside_an_id_are_not_read_as_numbers():
    ids, numbers = ids_and_numbers("Order ORD0000406 at STORE09 was ₹1,551.60.")
    assert ids == {"ORD0000406", "STORE09"}
    assert numbers == {1551.6}


def test_explanation_using_only_evidence_passes():
    explanation = ("Payment GW000000189 of ₹1,551.6 on 2026-01-02 is ₹7.82 less than "
                   "order ORD0000406 at STORE09, 1 day later.")
    assert unknown_ids_and_numbers(explanation, EVIDENCE) == []


def test_made_up_amount_is_rejected():
    # The model "rounded" the amount: 1552 is not in the evidence.
    explanation = "Payment GW000000189 of about ₹1,552 does not match order ORD0000406."
    assert unknown_ids_and_numbers(explanation, EVIDENCE) == ["1552"]


def test_made_up_id_is_rejected():
    explanation = "Payment GW000000189 probably belongs to order ORD0000407."
    assert unknown_ids_and_numbers(explanation, EVIDENCE) == ["ORD0000407"]


def test_text_without_numbers_passes():
    assert unknown_ids_and_numbers("Two orders fit this payment equally well.", EVIDENCE) == []


def test_claims_that_agree_with_the_evidence_pass():
    truth = {"reference_matches": False, "store_matches": True, "amount_matches": False}
    assert contradicted_claims(dict(truth), truth) == []


def test_each_contradicted_claim_is_listed():
    truth = {"reference_matches": False, "store_matches": True, "amount_matches": False}
    claims = {"reference_matches": True, "store_matches": True, "amount_matches": True}
    assert contradicted_claims(claims, truth) == ["reference_matches=true (evidence: false)",
                                                  "amount_matches=true (evidence: false)"]


# --- Prompt v2 wording rules ----------------------------------------------------------------

def test_v2_rejects_confirmed_in_any_case():
    assert overconfident_phrases("The payment should be confirmed as correct.") == ["confirmed"]
    assert overconfident_phrases("Confirmed: it matches.") == ["confirmed"]


def test_v2_rejects_is_linked_to():
    assert overconfident_phrases("Payment S1 is linked to order ORD0000001.") == ["is linked to"]
    assert overconfident_phrases("Payment S1 is  linked\nto ORD0000001.") == ["is linked to"]


def test_v2_rejects_correct_match():
    assert overconfident_phrases("This is the Correct Match for the order.") == ["correct match"]


def test_v2_lists_each_phrase_once():
    text = "It is confirmed and is linked to the order, the correct match; confirmed again."
    assert overconfident_phrases(text) == ["confirmed", "correct match", "is linked to"]


def test_v2_allows_saying_what_to_check():
    # "confirming" and "unconfirmed" are other words: only "confirmed" itself is rejected.
    text = ("The store cannot be verified from the narration; check it before confirming. "
            "The payment is in the unconfirmed queue.")
    assert overconfident_phrases(text) == []


def test_v2_rejects_bank_narration_for_wallet_and_gateway_payments():
    text = "The bank narration shows the store but no reference."
    assert wrong_channel_words(text, {"wallet"}) == ["bank narration (channel: wallet)"]
    assert wrong_channel_words(text, {"gateway"}) == ["bank narration (channel: gateway)"]


def test_v2_allows_bank_narration_when_a_payment_is_a_bank_payment():
    text = "The bank narration was truncated, so the store is missing."
    assert wrong_channel_words(text, {"bank"}) == []
    assert wrong_channel_words(text, {"bank", "gateway"}) == []      # UPI: bank/gateway decision


def test_v2_allows_the_channel_s_own_record():
    assert wrong_channel_words("The wallet record shows STORE13.", {"wallet"}) == []
