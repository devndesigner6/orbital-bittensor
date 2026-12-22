"""Select real, finalized v3 trades for an Orbital fork evaluation.

The final market block hash seeds the selection. It is unknown when miners
commit, and every selected input retains its on-chain transaction hash.
"""

from hashlib import sha256
from fractions import Fraction
import json


def build_replay(swaps, start_block, end_block, end_hash, sample=30, largest=10):
    if type(start_block) is not int or type(end_block) is not int or end_block <= start_block:
        raise ValueError("invalid pinned block interval")
    if not isinstance(end_hash, str) or len(end_hash) != 66 or not end_hash.startswith("0x"):
        raise ValueError("invalid pinned end hash")
    bytes.fromhex(end_hash[2:])
    if any(type(n) is not int or n < 0 for n in (sample, largest)) or sample + largest == 0:
        raise ValueError("invalid sample sizes")
    trades = []
    seen = set()
    for swap in swaps:
        tx = swap["transaction_hash"]
        if not isinstance(tx, str) or len(tx) != 66 or not tx.startswith("0x"):
            raise ValueError("invalid source transaction hash")
        bytes.fromhex(tx[2:])
        key = (tx.lower(), swap["log_index"])
        if key in seen or not start_block < swap["block"] <= end_block:
            raise ValueError("duplicate or out-of-window source trade")
        seen.add(key)
        a0, a1 = int(swap["amount0"]), int(swap["amount1"])
        if a0 > 0 > a1:
            usdc_in, amount_in, amount_out = True, a0, -a1
        elif a1 > 0 > a0:
            usdc_in, amount_in, amount_out = False, a1, -a0
        else:
            raise ValueError("source swap has no valid input and output")
        trades.append({"tx": tx, "block": swap["block"], "log_index": swap["log_index"],
                       "usdcIn": usdc_in, "amountIn": amount_in, "amountOut": amount_out})
    if not trades:
        raise ValueError("no real trades in pinned window")
    trades.sort(key=lambda trade: (trade["block"], trade["log_index"]))
    by_size = sorted(range(len(trades)), key=lambda i: (trades[i]["amountIn"], trades[i]["tx"]))
    # A hash-chosen offset means equal-sized public trades cannot always win
    # the same selection, while size strata and the largest trades are covered.
    offset = int.from_bytes(sha256(bytes.fromhex(end_hash[2:])).digest(), "big") % len(trades)
    count = min(sample, len(trades))
    selected = set(by_size[-largest:]) if largest else set()
    for k in range(count):
        rank = (k * len(trades) // count + offset) % len(trades)
        selected.add(by_size[rank])
    picked = [trades[i] for i in sorted(selected)]
    return {"source": "Finalized Arbitrum One Uniswap v3 USDC/USDT0 0.01% swaps",
            "sourceChainId": 42161, "fromBlock": start_block + 1, "toBlock": end_block,
            "toBlockHash": end_hash, "population": len(trades),
            "selection": {"method": "end-hash-seeded-size-strata-plus-largest", "sample": sample, "largest": largest},
            "tx": [trade["tx"] for trade in picked],
            "logIndex": [trade["log_index"] for trade in picked],
            "usdcIn": [trade["usdcIn"] for trade in picked],
            "amountIn": [trade["amountIn"] for trade in picked],
            "v3Paid": [trade["amountOut"] for trade in picked]}


def write_replay(path, replay):
    with open(path, "x", encoding="ascii") as stream:
        json.dump(replay, stream, sort_keys=True, separators=(",", ":"))


def stress_replays(swaps, end_hash, capital_per_asset):
    """Create sell waves from the public seed and observed trade sizes."""
    seed = bytes.fromhex(end_hash.removeprefix("0x"))
    if len(seed) != 32 or not swaps or type(capital_per_asset) is not int or capital_per_asset <= 0:
        raise ValueError("stress replay requires finalized market evidence and positive capital")
    input_sizes = sorted(abs(int(swap["amount0"])) for swap in swaps)
    mid_size = input_sizes[len(input_sizes) // 2]
    capital_raw = capital_per_asset * 10**6
    scenarios = []
    first_direction = bool(seed[0] & 1)
    for index, (low, high) in enumerate(((20, 50), (100, 300), (500, 1000), (1000, 1500))):
        entropy = sha256(seed + bytes([index])).digest()
        severity = low + int.from_bytes(entropy[:2], "big") % (high - low + 1)
        usdc_sells = first_direction if index % 2 == 0 else not first_direction
        sale_size = min(capital_raw // 4, max(mid_size, capital_raw * severity // 10_000, 1))
        amounts = [sale_size * k // 100 for k in (50, 100, 125, 30)]
        if min(amounts) == 0:
            raise ValueError("stress replay capital is too small")
        price = Fraction(10_000 - severity, 10_000)
        scenarios.append(({
            "kind": "seeded_stress",
            "source": "Seeded sell wave calibrated to finalized USDC/USDT0 flow",
            "scenario": index + 1,
            "seedBlockHash": end_hash,
            "shockBps": severity,
            "fromBlock": None,
            "toBlock": None,
            "population": len(swaps),
            "tx": [None] * len(amounts),
            "usdcIn": [usdc_sells, usdc_sells, usdc_sells, not usdc_sells],
            "amountIn": amounts,
        }, price if usdc_sells else 1 / price))
    return scenarios
