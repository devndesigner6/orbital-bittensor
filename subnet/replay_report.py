"""Compare the reference policies on pinned real flow and seeded stress forks."""

import argparse
import json
from pathlib import Path

from fork_evaluation import ForkEvaluator, UNIFORM_LADDER
from market import collect_history, rpc
from outcomes import collect_pinned, finalized_head
from strategy import choose_submission


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market-rpc", required=True)
    parser.add_argument("--fork-rpc", required=True)
    parser.add_argument("--end-block", type=int)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    finalized, _ = finalized_head(args.market_rpc)
    end = finalized if args.end_block is None else args.end_block
    if not 12_000 < end <= finalized:
        raise ValueError("the replay requires a finalized end block and a complete observation interval")
    start = end - 12_000
    start_hash, end_hash = (
        rpc(args.market_rpc, "eth_getBlockByNumber", [hex(block), False])["hash"]
        for block in (start, end)
    )
    snapshot = {"start_block": start, "start_hash": start_hash, "end_block": end, "end_hash": end_hash}
    history = collect_history(args.market_rpc, start, 12_000)
    future = collect_pinned(args.market_rpc, start, start_hash, end, end_hash)
    if not history or not future:
        raise ValueError("both replay windows require verified market trades")
    allocations = {"uniform": UNIFORM_LADDER}
    for strategy in ("baseline", "tight", "tail_hedged"):
        allocations[strategy] = choose_submission(0, strategy, history, 6, 6, "USDCUSDT0", mode=strategy).band_ppm
    evaluations, _ = ForkEvaluator(args.fork_rpc).compare(allocations.values(), history, future, snapshot)
    ranked = sorted(allocations, key=lambda name: evaluations[allocations[name]][0], reverse=True)
    results = {"snapshot": snapshot, "historical_trades": len(history), "unseen_trades": len(future),
               "scores": [{"strategy": name, "band_ppm": allocations[name], "score": str(evaluations[allocations[name]][0]),
                           "replays": evaluations[allocations[name]][1]} for name in ranked]}
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(results, stream, indent=2)
        stream.write("\n")
    for row in results["scores"]:
        print(row["strategy"], row["score"])


if __name__ == "__main__":
    main()
