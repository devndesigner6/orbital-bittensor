"""Exact Brier skill for resolved forecasts."""

from fractions import Fraction

from protocol import BAND_COUNT, PPM
from strategy import FORECAST_BPS, peg_quality_bps

MAX_BAND_PPM = PPM // 2
COPY_DISTANCE_PPM = PPM // 100


def valid_ladder(bands):
    return (len(bands) == BAND_COUNT and all(type(value) is int and 0 <= value <= MAX_BAND_PPM for value in bands)
            and sum(bands) == PPM)


def copied_miners(entries):
    """Keep the earliest eligible submission in each near-copy group."""
    kept = []
    copied = set()
    for hotkey, _, bands in sorted(entries, key=lambda entry: (entry[1], entry[0])):
        if not valid_ladder(bands):
            raise ValueError("copy detection requires capped ladders")
        if any(sum(abs(a - b) for a, b in zip(bands, first)) <= COPY_DISTANCE_PPM for first in kept):
            copied.add(hotkey)
        else:
            kept.append(bands)
    return copied


def worst_quarter(scores):
    if not scores:
        raise ValueError("stress scores are required")
    lowest = sorted(scores)[:max(1, len(scores) // 4)]
    return sum(lowest, Fraction(0)) / len(lowest)


def blend_ladder_skills(historical, unseen, stress):
    return (2 * historical + 5 * unseen + 3 * stress) / 10


def rolling_forecast_skill(scores):
    return sum(scores, Fraction(0)) / len(scores) if scores else Fraction(0)


def brier_skill(probabilities, outcomes, baseline, weights=None):
    if not probabilities or len(probabilities) != len(outcomes) or len(outcomes) != len(baseline):
        raise ValueError("forecasts, outcomes and baselines must have equal nonzero length")
    if any(type(value) is not int or not 0 <= value <= PPM for value in (*probabilities, *baseline)):
        raise ValueError("probabilities must be integer ppm")
    if any(type(value) is not int or value not in (0, 1) for value in outcomes):
        raise ValueError("outcomes must be binary")
    if weights is None:
        weights = (1,) * len(outcomes)
    if len(weights) != len(outcomes) or any(type(value) is not int or value <= 0 for value in weights):
        raise ValueError("weights must be positive integers for every outcome")
    loss = sum(w * (p - o * PPM) ** 2 for p, o, w in zip(probabilities, outcomes, weights))
    base_loss = sum(w * (p - o * PPM) ** 2 for p, o, w in zip(baseline, outcomes, weights))
    if base_loss == 0:
        raise ValueError("skill is undefined for a perfect baseline")
    return Fraction(base_loss - loss, base_loss)


def ladder_net_value(fees, depeg_loss, missed_trade_penalty, excess_execution_cost, gas_cost):
    """Score independently verified USD-denominated amounts in the same base unit.

    The caller must derive all inputs from the pinned evaluation and receipts;
    this arithmetic does not prove the data, nor set penalty policy.
    """
    values = (fees, depeg_loss, missed_trade_penalty, excess_execution_cost, gas_cost)
    if any(type(value) is not int or value < 0 for value in values):
        raise ValueError("metrics must be nonnegative integer values in one common unit")
    return fees - depeg_loss - missed_trade_penalty - excess_execution_cost - gas_cost


def combined_reward(ladder_skill, forecast_skill):
    """The proposal's 70/30 mix, after both independent edges are verified.

    Each edge is normalized to its fixed baseline, with zero meaning baseline
    quality. No missing component may be silently treated as zero.
    """
    if not isinstance(ladder_skill, Fraction) or not isinstance(forecast_skill, Fraction):
        raise ValueError("both verified rational skills are required")
    ladder_skill = max(Fraction(-1), min(Fraction(1), ladder_skill))
    forecast_skill = max(Fraction(-1), min(Fraction(1), forecast_skill))
    return max(Fraction(0), min(Fraction(2), 1 + Fraction(7, 10) * ladder_skill
                               + Fraction(3, 10) * forecast_skill))


def forecast_edge(submission, future_swaps, baseline_ppm, pair_name, token0_decimals, token1_decimals):
    """Out-of-sample Brier skill for every required pair threshold.

    ``future_swaps`` must come from a separately verified finalized window
    after the miner's reveal. A miner cannot omit difficult thresholds.
    """
    expected = {(pair_name, threshold) for threshold in FORECAST_BPS}
    found = {(forecast.asset, forecast.threshold_bps) for forecast in submission.forecasts}
    if found != expected or set(baseline_ppm) != expected:
        raise ValueError("forecast coverage or baseline does not match the challenge")
    if not future_swaps:
        raise ValueError("no future trades to resolve forecasts")
    forecast_by_key = {(forecast.asset, forecast.threshold_bps): forecast.probability_ppm for forecast in submission.forecasts}
    probabilities, outcomes, baseline, weights = [], [], [], []
    for swap in future_swaps:
        price = peg_quality_bps(int(swap["sqrt_price_x96"]), token0_decimals, token1_decimals)
        volume = abs(int(swap["amount0"]))
        if volume == 0:
            raise ValueError("zero-volume trade")
        for threshold in FORECAST_BPS:
            key = (pair_name, threshold)
            probabilities.append(forecast_by_key[key])
            baseline.append(baseline_ppm[key])
            outcomes.append(int(price < threshold))
            weights.append(volume)
    return brier_skill(probabilities, outcomes, baseline, weights)


def crossing_skill(submission, prices, baseline_ppm, pair_name):
    """Evaluate the probability of at least one threshold crossing in a week."""
    by_key = {(item.asset, item.threshold_bps): item.probability_ppm for item in submission.forecasts}
    keys = [(pair_name, threshold) for threshold in FORECAST_BPS]
    if set(by_key) != set(keys) or set(baseline_ppm) != set(keys) or not prices:
        raise ValueError("incomplete weekly forecast")
    worst_price = min(peg_quality_bps(price, 6, 6) for price in prices)
    return brier_skill([by_key[key] for key in keys], [int(worst_price < key[1]) for key in keys],
                       [baseline_ppm[key] for key in keys])
