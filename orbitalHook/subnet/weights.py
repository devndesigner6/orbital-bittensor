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
