"""Run candidate and baseline ladders against identical finalized market input."""

from fractions import Fraction
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time
from urllib.error import URLError

from market import ARBITRUM_ONE, USDC, USDT0, collect_history, rpc, verify_real_stable_market
from outcomes import finalized_head
from protocol import BAND_COUNT, PPM
from replay_builder import build_replay, write_replay
from scoring import ladder_net_value

ROOT = Path(__file__).resolve().parents[1] / "orbitalHook"
REALWORLD = ROOT / "script" / "realworld"
UNIFORM_LADDER = (PPM // BAND_COUNT + 1,) * (PPM % BAND_COUNT) + (
    PPM // BAND_COUNT,
) * (BAND_COUNT - PPM % BAND_COUNT)


def _word_call(url, address, data, block):
    return int(rpc(url, "eth_call", [{"to": address, "data": data}, block]), 16)


def _score(url, hook, seed_block, trades, price):
    fees = Fraction(0)
    lp_change = Fraction(0)
    manager = subprocess.check_output(
        ["cast", "call", hook, "poolManager()(address)", "--rpc-url", url],
        text=True, timeout=15,
    ).strip()
    balance_selector = subprocess.check_output(
        ["cast", "sig", "balanceOf(address,uint256)"], text=True, timeout=15,
    ).strip()
    for token, mark in ((USDC, price), (USDT0, Fraction(1))):
        # Orbital holds PoolManager claims. External ERC-20 balances on
        # the hook do not represent the reserves backing its positions.
        call = balance_selector + hook[2:].rjust(64, "0") + token[2:].rjust(64, "0")
        deposit = _word_call(url, manager, call, hex(seed_block))
        closing = _word_call(url, manager, call, "latest")
        if deposit <= 0:
            raise ValueError("fork deployment did not seed pool manager claims")
        index = int(subprocess.check_output(
            ["cast", "call", hook, "indexOf(address)(uint8)", token, "--rpc-url", url],
            text=True, timeout=15,
        ).split()[0])
        accrued = int(subprocess.check_output(
            ["cast", "call", hook, "feesAccrued(uint8)(uint256)", str(index), "--rpc-url", url],
            text=True, timeout=15,
        ).split()[0])
        fees += mark * Fraction(accrued, 10**12)
        lp_change += mark * (closing - deposit)

    missed = execution = Fraction(0)
    for trade in trades:
        if "out" not in trade["v3"]:
            continue
        mark = Fraction(1) if trade["direction"] == "USDC→USDT0" else price
        reference = trade["v3"]["out"]
        if "out" not in trade["orbital"]:
            missed += mark * reference
        else:
            execution += mark * max(0, reference - trade["orbital"]["out"])
    parts = {
        "fees": int(fees),
        "inventory_loss": int(max(Fraction(0), fees - lp_change)),
        "missed_trade_penalty": int(missed),
        "execution_disadvantage": int(execution),
    }
    parts["net_value"] = ladder_net_value(*parts.values(), 0)
    return parts


class ForkEvaluator:
    def __init__(self, fork_rpc, capital_per_asset=1_000_000):
        self.fork_rpc = fork_rpc
        self.capital = capital_per_asset

    def run(self, allocation, snapshot, replay, final_price):
        if (len(allocation) != BAND_COUNT or sum(allocation) != PPM
                or any(type(value) is not int or value < 0 for value in allocation)):
            raise ValueError("invalid fork allocation")
        pinned = rpc(self.fork_rpc, "eth_getBlockByNumber", [hex(snapshot["start_block"]), False])
        if not pinned or pinned["hash"].lower() != snapshot["start_hash"].lower():
            raise ValueError("archive provider does not match the pinned market block")
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        args = ["anvil", "--silent", "--host", "127.0.0.1", "--port", str(port),
                "--fork-url", self.fork_rpc, "--fork-block-number", str(snapshot["start_block"])]
        with tempfile.TemporaryDirectory(prefix=".evaluation-", dir=REALWORLD) as temp:
            directory = Path(temp)
            with (directory / "anvil.log").open("w", encoding="utf-8") as logs:
                anvil = subprocess.Popen(args, stdout=logs, stderr=logs)
            try:
                for _ in range(120):
                    if anvil.poll() is not None:
                        diagnostics = (directory / "anvil.log").read_text(encoding="utf-8", errors="replace")
                        diagnostics = diagnostics.replace(self.fork_rpc, "<fork RPC>")
                        raise RuntimeError(f"Anvil exited while opening the pinned Arbitrum fork: {diagnostics[-1200:].strip()}")
                    try:
                        if "anvil" in rpc(url, "web3_clientVersion", []).lower():
                            break
                    except (URLError, TimeoutError):
                        time.sleep(0.5)
                else:
                    raise RuntimeError("Anvil did not open its loopback endpoint")
                if (int(rpc(url, "eth_chainId", []), 16) != ARBITRUM_ONE
                        or int(rpc(url, "eth_blockNumber", []), 16) != snapshot["start_block"]):
                    raise ValueError("Anvil fork does not match the pinned market block")
                upstream = rpc(self.fork_rpc, "eth_getBlockByNumber", [hex(snapshot["start_block"]), False])
                if not upstream or upstream["hash"].lower() != snapshot["start_hash"].lower():
                    raise ValueError("archive block changed while the fork opened")
                # Start execution from a local empty block. Some archives omit
                # Arbitrum-specific fields when serving full historical blocks.
                rpc(url, "anvil_mine", ["0x1"])
                replay_file = directory / "replay.json"
                write_replay(replay_file, replay)
                env = dict(os.environ, RPC=url, FORK="anvil",
                           FOUNDRY_BROADCAST=str(directory / "broadcast"),
                           CAPITAL_PER_ASSET=str(self.capital),
                           ORBITAL_REPLAY_PATH=str(replay_file), ORBITAL_REPLAY_OUTPUT=str(directory),
                           ORBITAL_LADDER_PPM=",".join(map(str, allocation)))
                try:
                    result = subprocess.run(["bash", "script/realworld/run.sh"], env=env, cwd=ROOT,
                                            capture_output=True, text=True, timeout=900)
                except subprocess.TimeoutExpired:
                    raise RuntimeError("fork replay exceeded its 15 minute deadline") from None
                if result.returncode != 0:
                    stage = next((line for line in reversed(result.stdout.splitlines()) if line.startswith("== ")), "")
                    diagnostics = re.sub(r"(?i)(?:0x)?[0-9a-f]{64}", "<redacted>", result.stderr)
                    diagnostics = diagnostics.replace(self.fork_rpc, "<fork RPC>")
                    raise RuntimeError(f"real market fork replay exited {result.returncode} {stage}: {diagnostics[-750:].strip()}")
                with (directory / "replay-plan.json").open(encoding="utf-8") as stream:
                    plan = json.load(stream)
                with (directory / "results.json").open(encoding="utf-8") as stream:
                    report = json.load(stream)
                seed_block = int((directory / "seed-block.txt").read_text(encoding="ascii"))
                metrics = _score(url, plan["hook"], seed_block, report["trades"], final_price)
                return {"capital_per_asset": self.capital, "metrics_usdt0_raw": metrics, **report}
            finally:
                anvil.terminate()
                try:
                    anvil.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    anvil.kill()
                    anvil.wait()

    def compare(self, allocations, future, snapshot):
        replay = build_replay(future, snapshot["start_block"], snapshot["end_block"], snapshot["end_hash"])
        price = Fraction(int(future[-1]["sqrt_price_x96"]) ** 2, 1 << 192)
        runs = {UNIFORM_LADDER: self.run(UNIFORM_LADDER, snapshot, replay, price)}
        reference = runs[UNIFORM_LADDER]["metrics_usdt0_raw"]["net_value"]
        normalization = max(abs(reference), sum(replay["amountIn"]) // 10_000, 1)
        scores = {}
        for allocation in dict.fromkeys(allocations):
            if allocation not in runs:
                runs[allocation] = self.run(allocation, snapshot, replay, price)
            run = runs[allocation]
            net_value = run["metrics_usdt0_raw"]["net_value"]
            scores[allocation] = Fraction(net_value - reference, normalization), run
        return scores, runs[UNIFORM_LADDER]


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run a real finalized Arbitrum swap through the uniform ladder")
    parser.add_argument("--market-rpc", required=True)
    parser.add_argument("--fork-rpc", default=os.getenv("ORBITAL_FORK_RPC"))
    args = parser.parse_args()
    verify_real_stable_market(args.market_rpc)
    head, end_hash = finalized_head(args.market_rpc)
    start = head - 12_000
    block = rpc(args.market_rpc, "eth_getBlockByNumber", [hex(start), False])
    history = collect_history(args.market_rpc, head, 12_000)
    replay = build_replay(history, start, head, end_hash, sample=0, largest=1)
    price = Fraction(int(history[-1]["sqrt_price_x96"]) ** 2, 1 << 192)
    print(json.dumps(ForkEvaluator(args.fork_rpc or args.market_rpc).run(
        UNIFORM_LADDER, {"start_block": start, "start_hash": block["hash"]}, replay, price,
    )))
