"""
guardrail.py - checks an explanation against its evidence: numbers, IDs and claims.

A language model can "hallucinate": write an amount, a date or an order ID that sounds right
but is not in the data. A reviewer might act on it. So every number and ID in the model's
explanation must also appear in the evidence packet the model was given; if one does not,
the explanation is rejected (explainer.py then shows a template instead).

The check is plain pattern matching, the same on both texts:
  - an ID is letters followed by digits, e.g. ORD0000281, GW000000121, STORE04;
  - a number is digits with optional commas and decimals, e.g. 2, 2026, 1,551.60.
Numbers are compared by value, so "1,551.6" in the text matches "1551.60" in the evidence.
The minus sign is ignored, so a gap of "-7.82" in the evidence allows "₹7.82 less".

Words cannot be checked that way (a model once wrote that a reference matched when the
evidence said there was none). So the model also states true/false claims, such as
reference_matches, and any claim that differs from the evidence rejects the explanation.

From prompt v2 on, two wording rules found by the human review of v1's answers:
  - no words that state a decision only the reviewer can make: "confirmed", "is linked to",
    "correct match" (whole words, any case, so "unconfirmed" and "confirming" pass);
  - "bank narration" only when the decision has a bank payment: wallet, gateway and platform
    payments have their own records, not a narration.

From prompt v3 on, two more rules found by the human review of v2's answers:
  - the word "narration" on its own is also rejected when no payment is a bank payment
    (a v2 answer said a wallet payment's store "matches the narration" and passed);
  - the explanation must state at least one amount from the evidence (what was paid, what
    was ordered, or the gap), so it cannot be a generic sentence with no facts in it.

Action guardrail, for every prompt version (action_check): the checks above test facts, and
an action is not a fact in the evidence. A held-out v3 answer passed all of them yet called
two payments and two orders a possible duplicate. So the suggested action shown is always
the one the review reason implies (the rule's), and a shown answer whose action differs is
marked "model disagreed": its text stays visible, flagged, for the reviewer to read with care.
"""

import re

ID_PATTERN = re.compile(r"\b[A-Za-z]+\d[A-Za-z0-9]*\b")
NUMBER_PATTERN = re.compile(r"\d[\d,]*(?:\.\d+)?")
DATE_PATTERN = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
OVERCONFIDENT_PATTERN = re.compile(r"\b(confirmed|is\s+linked\s+to|correct\s+match)\b", re.IGNORECASE)
BANK_NARRATION_PATTERN = re.compile(r"\bbank\s+narrations?\b", re.IGNORECASE)
NARRATION_PATTERN = re.compile(r"\bnarrations?\b", re.IGNORECASE)
MODEL_DISAGREED = "model disagreed"


def ids_and_numbers(text):
    """The set of IDs and the set of number values that appear in a text."""
    ids = set(ID_PATTERN.findall(text))
    without_ids = ID_PATTERN.sub(" ", text)   # so the digits inside an ID are not read as numbers
    numbers = {float(found.replace(",", "")) for found in NUMBER_PATTERN.findall(without_ids)}
    return ids, numbers


def unknown_ids_and_numbers(explanation, evidence_text):
    """IDs and numbers in the explanation that are not in the evidence. Empty list = passes."""
    ids, numbers = ids_and_numbers(explanation)
    known_ids, known_numbers = ids_and_numbers(evidence_text)
    unknown_ids = sorted(ids - known_ids)
    unknown_numbers = [f"{number:g}" for number in sorted(numbers - known_numbers)]
    return unknown_ids + unknown_numbers


def contradicted_claims(claims, true_claims):
    """Claims whose true/false value is not what the evidence shows. Empty list = passes.

    claims: what the model says, e.g. {"reference_matches": True, ...}.
    true_claims: the same claims worked out from the evidence packet.
    """
    return [f"{name}={str(claims[name]).lower()} (evidence: {str(value).lower()})"
            for name, value in true_claims.items() if claims[name] != value]


def overconfident_phrases(explanation):
    """Phrases that state a decision only the reviewer can make (v2 rule). Empty list = passes."""
    found = OVERCONFIDENT_PATTERN.findall(explanation)
    return sorted({" ".join(phrase.lower().split()) for phrase in found})


def wrong_channel_words(explanation, channels):
    """"bank narration" in a decision with no bank payment (v2 rule). Empty list = passes.

    channels: the channels of the decision's payments, e.g. {"wallet"}.
    """
    if "bank" in channels or not BANK_NARRATION_PATTERN.search(explanation):
        return []
    return [f"bank narration (channel: {', '.join(sorted(channels))})"]


def narration_words(explanation, channels):
    """The word "narration", with or without "bank", in a decision with no bank payment
    (v3 rule, wider than v2's). Empty list = passes."""
    if "bank" in channels or not NARRATION_PATTERN.search(explanation):
        return []
    return [f"narration (channel: {', '.join(sorted(channels))})"]


def amounts_in_text(text):
    """The number values in a text that could be amounts: digits inside IDs and dates are not
    counted, so "2026-01-05" is not read as the amounts 2026, 1 and 5."""
    _, numbers = ids_and_numbers(DATE_PATTERN.sub(" ", text))
    return numbers


def unstated_amounts(explanation, amounts):
    """The evidence's amounts, if the explanation states none of them (v3 rule).
    Empty list = passes.

    amounts: the amount values in the evidence (explainer.evidence_amounts).
    """
    if amounts_in_text(explanation) & amounts:
        return []
    return ["none of " + ", ".join(f"₹{amount:.2f}" for amount in sorted(amounts))]


def action_check(model_action, rule_action, source):
    """The action guardrail, the same for every prompt version: "model disagreed" if the
    model's text is shown (source "model") but the model suggested an action other than the
    rule's, else None. A rejected answer shows the template, which follows the rule, so there
    is nothing to flag. The rule's action is the one shown either way; sql/13 applies the
    same check."""
    if source == "model" and model_action != rule_action:
        return MODEL_DISAGREED
    return None
