"""
sample.py - picks the stratified sample of review decisions used to check the AI explanations.

The model is asked only about a sample of decisions, and the evaluation is reported on that
sample (a free API plan answers about 225 decisions a day). The sample is stratified:
decisions are put into groups by tier, channel and review reason, and each group gets a share
of the sample equal to its share of all decisions, so the sample has the same mix as the
whole queue.

Within a group, decisions are taken in one fixed random order (seed in config.py). The
explainer asks the model in that same order, so the chosen decisions are the ones the model
answered first: a re-run takes them from the cache and needs no new API calls.
"""

import math
import random


def random_order(decision_ids, seed):
    """All decision ids in one fixed random order: the same seed always gives the same order."""
    ordered = sorted(decision_ids)
    random.Random(seed).shuffle(ordered)
    return ordered


def stratum_of(decisions):
    """The group of each decision: tier | channels | review reasons."""
    return decisions["tier"] + " | " + decisions["channels"] + " | " + decisions["review_reasons"]


def allocate(group_sizes, sample_size):
    """How many decisions to take from each group, in proportion to its size.

    Each group first gets the whole part of its exact share. The few places left over go to
    the groups with the largest fractions (the largest remainder method), so the parts add
    up to exactly sample_size. Ties go to the group whose name sorts first.
    """
    total = sum(group_sizes.values())
    exact = {group: sample_size * size / total for group, size in group_sizes.items()}
    taken = {group: math.floor(share) for group, share in exact.items()}
    left_over = sample_size - sum(taken.values())
    largest_fraction_first = sorted(exact, key=lambda group: (taken[group] - exact[group], group))
    for group in largest_fraction_first[:left_over]:
        taken[group] += 1
    return taken


def stratified_sample(decisions, sample_size, seed):
    """decisions (one row each, with tier, channels, review_reasons) plus two new columns:
    stratum, and in_sample (True for the chosen decisions)."""
    decisions = decisions.assign(stratum=stratum_of(decisions))
    rank = {decision_id: position
            for position, decision_id in enumerate(random_order(decisions["decision_id"], seed))}
    wanted = allocate(decisions["stratum"].value_counts().to_dict(), sample_size)
    chosen = []
    for group, count in wanted.items():
        ids = decisions.loc[decisions["stratum"] == group, "decision_id"]
        chosen += sorted(ids, key=rank.get)[:count]   # the first ones in the random order
    return decisions.assign(in_sample=decisions["decision_id"].isin(chosen))


def held_out_sample(decisions, excluded_ids, sample_size, seed):
    """The ids of a second stratified sample, sorted, none of them in excluded_ids.

    Used to check a prompt on decisions that were not used to write it. decisions: one row
    each, with tier, channels and review_reasons. The groups get shares of the decisions left
    after the exclusion, the same way stratified_sample shares out the whole queue.
    """
    left = decisions[~decisions["decision_id"].isin(excluded_ids)]
    left = left[["decision_id", "tier", "channels", "review_reasons"]]
    chosen = stratified_sample(left, sample_size, seed)
    return sorted(chosen.loc[chosen["in_sample"], "decision_id"])
