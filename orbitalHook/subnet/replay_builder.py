"""Select real, finalized v3 trades for an Orbital fork evaluation.

The final market block hash seeds the selection. It is unknown when miners
commit, and every selected input retains its on-chain transaction hash.
"""

from hashlib import sha256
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
    selected = set(by_size[-min(largest, len(trades)):])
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
