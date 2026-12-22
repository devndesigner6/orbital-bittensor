"""Convert validator-verified scores to Bittensor testnet weights."""

import math


def eligible_weights(scores):
    """Validate verified scores; omit zeroes and fail closed for an empty set."""
    if not isinstance(scores, dict):
        raise ValueError("scores must map integer UIDs to verified rewards")
    weights = {}
    for uid, score in scores.items():
        if type(uid) is not int or uid < 0:
            raise ValueError("invalid miner UID")
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 2:
            raise ValueError("reward must be finite and between zero and two")
        if score > 0:
            weights[uid] = float(score)
    if not weights:
        raise ValueError("no positive verified scores")
    return dict(sorted(weights.items()))


def rank_weights(scores):
    """Share the average rank for ties, then normalize to a total of one."""
    valid = eligible_weights(scores)
    ordered = sorted(valid, key=lambda uid: (valid[uid], uid))
    ranks = {}
    lo = 0
    while lo < len(ordered):
        hi = lo + 1
        while hi < len(ordered) and valid[ordered[hi]] == valid[ordered[lo]]:
            hi += 1
        rank = (lo + 1 + hi) / 2
        for uid in ordered[lo:hi]:
            ranks[uid] = rank
        lo = hi
    total = sum(ranks.values())
    return {uid: ranks[uid] / total for uid in sorted(ranks)}


def matches_rank(actual, expected):
    """Allow the SDK's u16 weight quantization, but no missing targets."""
    observed = {int(uid): value for uid, value in actual.items() if value > 0}
    target = {int(uid): value for uid, value in expected.items()}
    return (bool(target) and observed.keys() == target.keys()
            and all(abs(observed[uid] - target[uid]) <= 2 / 65535 for uid in target))
