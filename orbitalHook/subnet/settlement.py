"""Resolve Orbital ladders and forecasts and publish testnet weights."""

import asyncio
from collections import Counter
import json

import bittensor as bt

from market import ARBITRUM_ONE, USDC_USDT0_POOL, collect_history
from outcomes import collect_pinned, forecast_window
from protocol import Forecast, Submission
from scoring import combined_reward, crossing_skill
from strategy import choose_submission
from weights import eligible_weights


async def settle_epoch(client, wallet, netuid, epoch, commits, markets, market_rpc, ladder_evaluator=None):
    snapshot = markets.get(epoch)
    if snapshot is None or snapshot["end_block"] is None or snapshot["result_json"] is not None:
        return None
    start, end = snapshot["start_block"], snapshot["end_block"]
    reveals = commits.revealed(epoch)
    if not reveals:
        result = {"epoch": epoch, "weight_status": "no_reveals"}
        markets.finish(epoch, result, None)
        return result
    window = await asyncio.to_thread(forecast_window, market_rpc, start, snapshot["start_hash"])
    if window is None:
        return None
    history_swaps = await asyncio.to_thread(collect_history, market_rpc, start)
    future = await asyncio.to_thread(collect_pinned, market_rpc, start, snapshot["start_hash"], end, snapshot["end_hash"])
    if not history_swaps or not future:
        result = {"epoch": epoch, "weight_status": "no_verified_trades"}
        markets.finish(epoch, result, None)
        return result
    if ladder_evaluator is None:
        # Publishing forecast-only weights would violate the advertised
        # incentive mechanism. Keep the epoch open until its fork replay is
        # independently evaluated and receipt evidence is available.
        return {"epoch": epoch, "weight_status": "awaiting_verified_ladder_replay",
                "source_chain_id": ARBITRUM_ONE, "pool": USDC_USDT0_POOL,
                "start_block": start, "end_block": end, "future_swaps": len(future)}
    baseline = choose_submission(epoch, "BASELINE", history_swaps, 6, 6, "USDCUSDT0")
    baseline_ppm = {(f.asset, f.threshold_bps): f.probability_ppm for f in baseline.forecasts}
    graph = await client.subnets.metagraph(netuid)
    me = graph.by_hotkey(wallet.hotkey.ss58_address)
    if me is None or not me.validator_permit:
        raise ValueError("validator permit missing on testnet subnet")
    candidates = {}
    for hotkey, serialized, _, _ in reveals:
        neuron = graph.by_hotkey(hotkey)
        if neuron is None or neuron.hotkey == me.hotkey:
            continue
        payload = json.loads(serialized)
        submission = Submission(epoch, hotkey, tuple(payload["band_ppm"]),
                                tuple(Forecast(**item) for item in payload["forecasts"]))
        try:
            skill = crossing_skill(submission, window["prices"], baseline_ppm, "USDCUSDT0")
        except ValueError:
            continue
        candidates[hotkey] = (neuron, submission, skill)
    rewards, evidence, baseline_replay = {}, {}, None
    if candidates:
        evaluations, baseline_replay = await asyncio.to_thread(
            ladder_evaluator.compare, [submission.band_ppm for _, submission, _ in candidates.values()],
            future, snapshot,
        )
    strategies = Counter((s.band_ppm, tuple(sorted(s.forecasts))) for _, s, _ in candidates.values())
    for hotkey, (neuron, submission, skill) in candidates.items():
        ladder_skill, replay = evaluations[submission.band_ppm]
        identical = strategies[(submission.band_ppm, tuple(sorted(submission.forecasts)))]
        reward = float(combined_reward(ladder_skill, skill) / identical)
        rewards[neuron.uid] = reward
        evidence[hotkey] = {"uid": neuron.uid,
                            "ladder_skill_num": ladder_skill.numerator,
                            "ladder_skill_den": ladder_skill.denominator,
                            "forecast_skill_num": skill.numerator,
                            "forecast_skill_den": skill.denominator, "reward": reward,
                            "identical_submissions": identical, "band_ppm": submission.band_ppm, "replay": replay}
    result = {"epoch": epoch, "netuid": netuid, "source_chain_id": ARBITRUM_ONE, "pool": USDC_USDT0_POOL,
              "start_block": start, "start_hash": snapshot["start_hash"],
              "end_block": end, "end_hash": snapshot["end_hash"],
              "future_swaps": len(future), "miners": evidence, "baseline_replay": baseline_replay,
              "forecast_window": {key: value for key, value in window.items() if key != "prices"}}
    if not rewards or not any(rewards.values()):
        markets.finish(epoch, {**result, "weight_status": "no_positive_verified_rewards"}, None)
        return {**result, "weight_status": "no_positive_verified_rewards"}
    weights = eligible_weights(rewards)
    intent = bt.SetWeights(netuid=netuid, weights=weights)
    submission_result = await client.execute(intent, wallet)
    if not submission_result.success:
        raise RuntimeError(f"testnet weight submission failed: {submission_result.error}")
    block_hash = submission_result.block_hash
    markets.finish(epoch, {**result, "weight_status": "submitted", "weights": weights}, block_hash)
    return {**result, "weight_status": "submitted", "weight_block_hash": block_hash}
