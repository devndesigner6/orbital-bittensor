"""Run candidate and baseline ladders against identical finalized market input."""

from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import tempfile
import time
from urllib.error import URLError

from market import ARBITRUM_ONE, USDC, USDT0, collect_history, rpc, verify_real_stable_market
from archive_rpc import paced_archive_rpc
from outcomes import finalized_head
from protocol import BAND_COUNT, PPM
from replay_builder import build_replay, stress_replays, write_replay
from scoring import blend_ladder_skills, ladder_net_value, worst_quarter

ROOT = Path(__file__).resolve().parents[1]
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
    def __init__(self, fork_rpc, capital_per_asset=1_000_000, cache_dir=None):
        self.fork_rpc = fork_rpc
        self.capital = capital_per_asset
        self.cache_dir = cache_dir
        self.state_reads = {}
        self.revision = None
        if cache_dir is not None:
            paths = ["src", "script", "subnet", "foundry.toml", "foundry.lock", "remappings.txt", "lib"]
            revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True).stdout
            changes = subprocess.run(
                ["git", "diff", "--ignore-submodules=dirty", "HEAD", "--", *paths],
                cwd=ROOT, capture_output=True, check=True,
            ).stdout
            self.revision = sha256(revision + changes).hexdigest()
            cache_dir.mkdir(parents=True, exist_ok=True)

    def run_cached(self, allocation, snapshot, replay, price):
        if self.cache_dir is None:
            return self.run(allocation, snapshot, replay, price)
        inputs = (self.revision, self.capital, allocation, snapshot["start_block"], snapshot["start_hash"],
                  replay, str(price))
        digest = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        path = self.cache_dir / f"{digest}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        report = self.run(allocation, snapshot, replay, price)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.cache_dir, delete=False) as stream:
            temp_path = Path(stream.name)
            try:
                json.dump(report, stream, separators=(",", ":"))
                stream.close()
                temp_path.replace(path)
            finally:
                temp_path.unlink(missing_ok=True)
        return report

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
        archive_proxy = paced_archive_rpc(self.fork_rpc, pinned_block=hex(snapshot["start_block"]),
                                          block_hash=pinned["hash"], state_reads=self.state_reads)
        with archive_proxy as archive, tempfile.TemporaryDirectory(prefix=".evaluation-", dir=REALWORLD) as temp:
            args = ["anvil", "--silent", "--host", "127.0.0.1", "--port", str(port), "--accounts", "0",
                    "--compute-units-per-second", "75", "--fork-retry-backoff", "5000",
                    "--fork-url", archive, "--fork-block-number", str(snapshot["start_block"])]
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
                env = dict(os.environ, RPC=url, FORK="anvil", ORBITAL_FRESH_FORK="1",
                           FOUNDRY_BROADCAST=str(directory / "broadcast"),
                           FOUNDRY_CACHE_PATH=str(directory / "cache"),
                           CAPITAL_PER_ASSET=str(self.capital),
                           ORBITAL_REPLAY_PATH=str(replay_file), ORBITAL_REPLAY_OUTPUT=str(directory),
                           ORBITAL_STRESS_REPLAY="true" if replay.get("kind") == "seeded_stress" else "false",
                           ORBITAL_LADDER_PPM=",".join(map(str, allocation)))
                with subprocess.Popen(
                    ["bash", "script/realworld/run.sh"], env=env, cwd=ROOT,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=os.name == "posix",
                ) as runner:
                    try:
                        output, errors = runner.communicate(timeout=2100)
                    except subprocess.TimeoutExpired:
                        if os.name == "posix":
                            os.killpg(runner.pid, signal.SIGKILL)
                        else:
                            runner.kill()
                        output, _ = runner.communicate()
                        stage = next((line for line in reversed(output.splitlines()) if line.startswith("== ")), "")
                        raise RuntimeError(f"fork replay exceeded its 35 minute deadline {stage}".rstrip()) from None
                if runner.returncode != 0:
                    stage = next((line for line in reversed(output.splitlines()) if line.startswith("== ")), "")
                    diagnostics = re.sub(r"(?i)(?:0x)?[0-9a-f]{64}", "<redacted>", errors)
                    diagnostics = diagnostics.replace(self.fork_rpc, "<fork RPC>")
                    raise RuntimeError(f"real market fork replay exited {runner.returncode} {stage}: {diagnostics[-750:].strip()}")
                with (directory / "replay-plan.json").open(encoding="utf-8") as stream:
                    plan = json.load(stream)
                with (directory / "results.json").open(encoding="utf-8") as stream:
                    report = json.load(stream)
                seed_block = int((directory / "seed-block.txt").read_text(encoding="ascii"))
                metrics = _score(url, plan["hook"], seed_block, report["trades"], final_price)
                provenance = {key: replay[key] for key in
                              ("source", "kind", "toBlockHash", "seedBlockHash", "scenario", "shockBps") if key in replay}
                return {"capital_per_asset": self.capital, "metrics_usdt0_raw": metrics, "input": provenance, **report}
            finally:
                anvil.terminate()
                try:
                    anvil.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    anvil.kill()
                    anvil.wait()

    def compare(self, allocations, history, future, snapshot):
        """Check every allocation on identical forks with receipt-based scoring."""
        allocations = tuple(dict.fromkeys(allocations))
        first = min(swap["block"] for swap in history) - 1
        history_start = rpc(self.fork_rpc, "eth_getBlockByNumber", [hex(first), False])
        if not history_start or not history_start.get("hash"):
            raise ValueError("historical fork boundary unavailable")
        historical = build_replay(history, first, snapshot["start_block"], snapshot["start_hash"], sample=8, largest=3)
        unseen = build_replay(future, snapshot["start_block"], snapshot["end_block"], snapshot["end_hash"], sample=12, largest=5)
        stress = stress_replays(future, snapshot["end_hash"], self.capital)
        sources = [
            ("historical", {"start_block": first, "start_hash": history_start["hash"]}, historical,
             Fraction(int(history[-1]["sqrt_price_x96"]) ** 2, 1 << 192)),
            ("unseen", snapshot, unseen, Fraction(int(future[-1]["sqrt_price_x96"]) ** 2, 1 << 192)),
            *((f"stress_{i + 1}", snapshot, replay, price) for i, (replay, price) in enumerate(stress)),
        ]
        baselines = {}
        scores = {allocation: {} for allocation in allocations}
        for label, origin, replay, price in sources:
            baseline = self.run_cached(UNIFORM_LADDER, origin, replay, price)
            reference = baseline["metrics_usdt0_raw"]["net_value"]
            normalization = max(abs(reference), sum(replay["amountIn"]) // 10_000, 1)
            baselines[label] = baseline
            for allocation in allocations:
                report = baseline if allocation == UNIFORM_LADDER else self.run_cached(allocation, origin, replay, price)
                edge = Fraction(report["metrics_usdt0_raw"]["net_value"] - reference, normalization)
                scores[allocation][label] = edge, report
        result = {}
        for allocation, runs in scores.items():
            tail = worst_quarter([runs[label][0] for label in runs if label.startswith("stress_")])
            combined = blend_ladder_skills(runs["historical"][0], runs["unseen"][0], tail)
            result[allocation] = combined, {
                label: {"score": str(edge), "report": report} for label, (edge, report) in runs.items()
            }
        return result, baselines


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
