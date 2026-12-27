"""Resolve Orbital ladders and forecasts and publish testnet weights."""

import asyncio
from fractions import Fraction
import json

from market import ARBITRUM_ONE, USDC_USDT0_POOL, collect_history
from outcomes import collect_pinned, forecast_window
from protocol import Forecast, Submission
from scoring import combined_reward, copied_miners, crossing_skill, rolling_forecast_skill, valid_ladder
from strategy import FORECAST_BPS, choose_submission
from weights import matches_rank, rank_weights


def _submission(epoch, hotkey, serialized):
    payload = json.loads(serialized)
    return Submission(epoch, hotkey, tuple(payload["band_ppm"]),
                      tuple(Forecast(**item) for item in payload["forecasts"]))


def _covers_forecast(submission):
    return {(f.asset, f.threshold_bps) for f in submission.forecasts} == {
        ("USDCUSDT0", threshold) for threshold in FORECAST_BPS
    }


async def resolve_forecasts(commits, markets, market_rpc, market_timestamp):
    """Record mature forecast outcomes independently of the next ladder score."""
    for epoch in markets.pending_forecasts(market_timestamp):
        snapshot = markets.get(epoch)
        start = snapshot["start_block"]
        history = await asyncio.to_thread(collect_history, market_rpc, start)
        if not history:
            continue
        # The v3 square-root price is unchanged after the last Swap event at or before the start block.
        initial_price = int(history[-1]["sqrt_price_x96"])
        window = await asyncio.to_thread(forecast_window, market_rpc, start, snapshot["start_hash"], initial_price)
        if window is None:
            continue
        baseline = choose_submission(epoch, "BASELINE", history, 6, 6, "USDCUSDT0")
        baseline_ppm = {(f.asset, f.threshold_bps): f.probability_ppm for f in baseline.forecasts}
        scores = {}
        for hotkey, serialized, _, _ in commits.revealed(epoch):
            proposal = _submission(epoch, hotkey, serialized)
            if not _covers_forecast(proposal):
                continue
            skill = crossing_skill(proposal, window["prices"], baseline_ppm, "USDCUSDT0")
            if not any(f.probability_ppm for f in proposal.forecasts):
                skill = min(Fraction(0), skill)
            scores[hotkey] = skill
        markets.record_forecast(epoch, window["end_block"], window["end_hash"], scores)


async def confirm_submitted_weights(client, netuid, validator_hotkey, markets):
    submitted = markets.submitted_weights()
    if not submitted:
        return
    finalized = await client.finalized_block()
    graph = await client.subnets.metagraph(netuid, block=finalized)
    validator = graph.by_hotkey(validator_hotkey)
    if validator is None:
        return
    pending = await client.weights.timelocked_weight_commits(netuid=netuid, block=finalized)
    if any(entry["hotkey"] == validator_hotkey for entries in pending.values() for entry in entries):
        return
    matrix = await client.weights.weights(netuid=netuid, block=finalized)
    row = matrix.get(validator.uid, matrix.get(str(validator.uid), {}))
    for epoch, submission_hash, evidence in submitted:
        submitted_block = int(await client.query(("System", "Number"), block_hash=submission_hash))
        if finalized <= submitted_block:
            continue
        if not matches_rank(row, evidence["weights"]):
            continue
        registered = {str(neuron.uid): neuron.hotkey for neuron in graph.neurons}
        expected = {str(item["uid"]): hotkey for hotkey, item in evidence["miners"].items()
                    if str(item["uid"]) in evidence["weights"]}
        if any(registered.get(uid) != hotkey for uid, hotkey in expected.items()):
            continue
        markets.confirm_weights(epoch, finalized, row)
        print(json.dumps({"epoch": epoch, "weight_status": "applied", "verified_block": finalized}))


async def settle_epoch(client, wallet, netuid, epoch, commits, markets, market_rpc, ladder_evaluator=None):
    snapshot = markets.get(epoch)
    if snapshot is None or snapshot["end_block"] is None or snapshot["result_json"] is not None:
        return None
    start, end = snapshot["start_block"], snapshot["end_block"]
    reveals = commits.revealed(epoch)
    if len(reveals) < 2:
        result = {"epoch": epoch, "weight_status": "insufficient_competing_miners", "reveals": len(reveals)}
        markets.finish(epoch, result, None)
        return result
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
    graph = await client.subnets.metagraph(netuid)
    me = graph.by_hotkey(wallet.hotkey.ss58_address)
    if me is None or not me.validator_permit:
        raise ValueError("validator permit missing on testnet subnet")
    candidates, evidence = {}, {}
    for hotkey, serialized, _, reveal_block in reveals:
        neuron = graph.by_hotkey(hotkey)
        if neuron is None or neuron.hotkey == me.hotkey or neuron.coldkey == me.coldkey:
            continue
        submission = _submission(epoch, hotkey, serialized)
        if not valid_ladder(submission.band_ppm) or not _covers_forecast(submission):
            evidence[hotkey] = {"uid": neuron.uid, "reward": 0, "reason": "band_cap_or_forecast_coverage"}
            continue
        commit_block = commits.commit_block(epoch, hotkey)
        candidates[hotkey] = (neuron, submission, reveal_block if commit_block is None else commit_block)

    copies = copied_miners([(hotkey, block, proposal.band_ppm)
                           for hotkey, (_, proposal, block) in candidates.items()])
    for hotkey in sorted(copies):
        neuron, _, _ = candidates.pop(hotkey)
        evidence[hotkey] = {"uid": neuron.uid, "reward": 0, "reason": "near_duplicate"}
    if len(candidates) < 2:
        result = {"epoch": epoch, "weight_status": "insufficient_competing_miners", "miners": evidence,
                  "eligible_miners": len(candidates)}
        markets.finish(epoch, result, None)
        return result
    rewards, baseline_replay = {}, None
    if candidates:
        evaluations, baseline_replay = await asyncio.to_thread(
            ladder_evaluator.compare, [submission.band_ppm for _, submission, _ in candidates.values()],
            history_swaps, future, snapshot,
        )
    for hotkey, (neuron, submission, commit_block) in candidates.items():
        ladder_skill, replay = evaluations[submission.band_ppm]
        matured = markets.forecast_history(hotkey, epoch, start)
        skill = rolling_forecast_skill(matured)
        # Zero contributes no forecast edge while a miner has no resolved outcomes.
        reward = float(combined_reward(ladder_skill, skill))
        rewards[neuron.uid] = reward
        evidence[hotkey] = {"uid": neuron.uid, "commit_block": commit_block,
                            "ladder_skill_num": ladder_skill.numerator,
                            "ladder_skill_den": ladder_skill.denominator,
                            "forecast_skill_num": skill.numerator,
                            "forecast_skill_den": skill.denominator, "forecast_history_count": len(matured),
                            "forecast_status": "resolved_history" if matured else "awaiting_first_outcome",
                            "reward": reward, "band_ppm": submission.band_ppm, "replay": replay}
    result = {"epoch": epoch, "netuid": netuid, "source_chain_id": ARBITRUM_ONE, "pool": USDC_USDT0_POOL,
              "start_block": start, "start_hash": snapshot["start_hash"],
              "end_block": end, "end_hash": snapshot["end_hash"],
              "future_swaps": len(future), "miners": evidence, "baseline_replay": baseline_replay,
              "score_weights": {"historical": 20, "unseen": 50, "stress": 30}}
    if not rewards or not any(rewards.values()):
        markets.finish(epoch, {**result, "weight_status": "no_positive_verified_rewards"}, None)
        return {**result, "weight_status": "no_positive_verified_rewards"}
    weights = rank_weights(rewards)
    import bittensor as bt

    intent = bt.SetWeights(netuid=netuid, uids=list(weights), weights=list(weights.values()))
    submission_result = await client.execute(intent, wallet)
    if not submission_result.success:
        raise RuntimeError(f"testnet weight submission failed: {submission_result.error}")
    block_hash = submission_result.block_hash
    if not block_hash:
        raise RuntimeError("testnet weight submission did not return a block receipt")
    markets.finish(epoch, {**result, "weight_status": "submitted", "weights": weights}, block_hash)
    return {**result, "weight_status": "submitted", "weight_block_hash": block_hash}
