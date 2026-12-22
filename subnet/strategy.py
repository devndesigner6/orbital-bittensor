"""Baseline miner policy trained on finalized real stablecoin swap prices.

This is a competitive miner implementation, not the validator's reward rule.
The validator must evaluate submissions against *future* trades separately.
"""

from fractions import Fraction

from protocol import BAND_COUNT, Forecast, PPM, Submission

# Exact menu in src/libraries/BandLib.sol. A lower threshold is a wider band.
DEPEG_BPS = (9999, 9998, 9995, 9990, 9985, 9980, 9975, 9970, 9960, 9950,
             9940, 9925, 9900, 9875, 9850, 9800, 9750, 9700, 9600, 9500,
             9400, 9200, 9000, 8800, 8500, 8000, 7500, 7000, 6000, 5000, 0)
FORECAST_BPS = DEPEG_BPS[:-1]
# Measured Arbitrum v3 LP ladder from script/lib/TierLadder.sol, in band order.
REFERENCE_LADDER_PPM = (
    110_000, 120_000, 410_000, 200_000, 0, 90_000, 0, 0, 0, 20_000,
    0, 0, 20_000, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 30_000,
)


def peg_quality_bps(sqrt_price_x96: int, token0_decimals: int, token1_decimals: int):
    """The weaker of token1/token0 and its inverse, in exact rational bps."""
    if type(sqrt_price_x96) is not int or sqrt_price_x96 <= 0 or sqrt_price_x96 >= 1 << 160:
        raise ValueError("invalid v3 sqrt price")
    if any(type(d) is not int or not 0 <= d <= 36 for d in (token0_decimals, token1_decimals)):
        raise ValueError("invalid token decimals")
    numerator = sqrt_price_x96 * sqrt_price_x96 * 10 ** token0_decimals
    denominator = (1 << 192) * 10 ** token1_decimals
    return Fraction(10_000 * min(numerator, denominator), max(numerator, denominator))


def choose_submission(epoch: int, hotkey: str, swaps: list[dict], token0_decimals: int,
                      token1_decimals: int, pair_name: str, mode: str = "baseline"):
    if mode not in ("baseline", "tight", "tail_hedged"):
        raise ValueError("unknown miner strategy")
    if not swaps:
        raise ValueError("cannot train on an empty finalized market window")
    if len(DEPEG_BPS) != BAND_COUNT or not pair_name.isascii() or not pair_name.isalnum() or not pair_name.isupper():
        raise ValueError("invalid band menu or pair name")
    observations = []
    for swap in swaps:
        quality = peg_quality_bps(int(swap["sqrt_price_x96"]), token0_decimals, token1_decimals)
        volume = abs(int(swap["amount0"]))
        if volume == 0:
            raise ValueError("zero-volume trade")
        observations.append((quality, volume))
    observations.sort(key=lambda item: item[0])
    total_volume = sum(volume for _, volume in observations)
    tail_cutoff = max(1, (total_volume + 99) // 100)
    seen = 0
    lower_tail = observations[0][0]
    for quality, volume in observations:
        seen += volume
        lower_tail = quality
        if seen >= tail_cutoff:
            break
    forecasts = []
    for threshold in FORECAST_BPS:
        below = sum(quality < threshold for quality, _ in observations)
        # Beta(1,1) smoothing prevents a zero-risk assertion from one sample.
        probability = ((below + 1) * PPM) // (len(observations) + 2)
        forecasts.append(Forecast(pair_name, threshold, probability))
    bands = list(REFERENCE_LADDER_PPM)
    if mode == "tight":
        # Concentrate around the deepest historical peg readings.
        band = next((i for i, threshold in enumerate(DEPEG_BPS[:-2]) if lower_tail >= threshold), BAND_COUNT - 3)
        bands = [0] * BAND_COUNT
        bands[band:band + 3] = [500_000, 300_000, 200_000]
    elif mode == "tail_hedged":
        # Reserve 40% for wider bands even when the recent market stayed calm.
        bands[0] -= 100_000
        bands[1] -= 100_000
        bands[2] -= 200_000
        target = min(range(12, 25), key=lambda i: (abs(forecasts[i].probability_ppm - 50_000), i))
        bands[target] += 150_000
        bands[target + 1] += 100_000
        bands[-1] += 150_000
    return Submission(epoch, hotkey, tuple(bands), tuple(forecasts))
