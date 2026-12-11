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
"""

import re

ID_PATTERN = re.compile(r"\b[A-Za-z]+\d[A-Za-z0-9]*\b")
NUMBER_PATTERN = re.compile(r"\d[\d,]*(?:\.\d+)?")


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
