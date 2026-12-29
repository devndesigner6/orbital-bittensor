"""Bittensor testnet validator: discover Orbital miners and verify signed replies.

The worker records commitments and reveals. Weight submission is deliberately
separate so it cannot run before a finalized, independently checked outcome.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import time
from pathlib import Path

import bittensor as bt
import httpx
from bittensor.result import RpcConnectionError

from commitments import CommitmentStore
from epochs import EpochSchedule
from fork_evaluation import ForkEvaluator
from nonce_store import SQLiteNonceStore
from outcomes import MarketEpochStore, market_at
from protocol import Forecast, Submission
from settlement import confirm_submitted_weights, resolve_forecasts, settle_epoch


def public_axon_url(axon):
    if not isinstance(axon, str):
        raise ValueError("miner axon must be a public IP:port endpoint")
    if axon.startswith("["):
        host, separator, port = axon[1:].partition("]:")
        if not separator:
            raise ValueError("invalid IPv6 axon endpoint")
    elif ":" in axon:
        host, port = axon.rsplit(":", 1)
    else:
        raise ValueError("invalid axon endpoint")
    address = ipaddress.ip_address(host)
    if not address.is_global or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("miner axon is not publicly reachable")
    return f"http://[{address}]:{port}" if address.version == 6 else f"http://{address}:{port}"


def _signed_request(wallet, receiver, path, raw):
    return bt.http_auth.sign(wallet, method="POST", path=path, body=raw, receiver_ss58=receiver)


async def query_miner(http, wallet, miner, path, epoch, nonce_store, validator_hotkey, local_url=None):
    base_url = local_url or public_axon_url(miner.axon)
    raw = json.dumps({"epoch": epoch}, separators=(",", ":")).encode()
    response = await http.post(base_url + path, content=raw, headers=_signed_request(wallet, miner.hotkey, path, raw))
    response.raise_for_status()
    if len(response.content) > 16_384:
        raise ValueError("miner response exceeds protocol size limit")
    bt.http_auth.verify(
        response.headers, response.content, method="POST", path=path + "-result",
        self_hotkey_ss58=validator_hotkey, expected_crypto_type=bt.CRYPTO_SR25519,
        nonce_store=nonce_store,
    )
    if response.headers.get("x-bittensor-hotkey") != miner.hotkey:
        raise ValueError("miner response signed by a different hotkey")
    return response.json()


async def sync_market_windows(client, schedule, block, markets, market_rpc):
    """Use fixed L1 timestamps, including competitive rounds missed during downtime."""
    current = schedule.at(block)["epoch"]
    recent = range(max(0, current - 1), current + 1)
    for epoch in (*recent, *markets.missed_closures(max(0, current - 1))):
        bounds = schedule.at(epoch * schedule.blocks_per_epoch)
        if block < bounds["observe_start"]:
            continue
        snapshot = markets.get(epoch)
        if snapshot is None:
            timestamp_ms = await client.query(("Timestamp", "Now"), block=bounds["observe_start"])
            pinned = await asyncio.to_thread(market_at, market_rpc, int(timestamp_ms) // 1000)
            if pinned is None:
                continue
            markets.start(epoch, *pinned)
            snapshot = markets.get(epoch)
        if snapshot["end_block"] is None and block > bounds["observe_end"]:
            timestamp_ms = await client.query(("Timestamp", "Now"), block=bounds["observe_end"])
            pinned = await asyncio.to_thread(market_at, market_rpc, int(timestamp_ms) // 1000)
            if pinned is not None and pinned[0] > snapshot["start_block"]:
                markets.end(epoch, *pinned[:2])


def local_miner_urls(entries):
    urls = {}
    for entry in entries.split(","):
        if not entry:
            continue
        hotkey, separator, port = entry.partition(":")
        if not separator or not hotkey or hotkey in urls or not port.isdecimal() or not 1 <= int(port) <= 65535:
            raise ValueError("invalid loopback miner mapping")
        urls[hotkey] = f"http://127.0.0.1:{port}"
    return urls


async def run_once(client, http, wallet, netuid, store, nonces, schedule, markets, market_rpc, local_miners=None):
    graph = await client.subnets.metagraph(netuid)
    validator_hotkey = wallet.hotkey.ss58_address
    me = graph.by_hotkey(validator_hotkey)
    if me is None:
        raise ValueError("validator hotkey is not registered on the testnet subnet")
    if not me.validator_permit:
        return {"netuid": netuid, "phase": "waiting_for_validator_permit", "accepted": 0}
    status = schedule.at(await client.block())
    await sync_market_windows(client, schedule, status["block"], markets, market_rpc)
    if status["phase"] == "observe":
        return {"epoch": status["epoch"], "phase": "observe", "accepted": 0}
    accepted = 0
    for miner in graph.neurons:
        local_url = (local_miners or {}).get(miner.hotkey)
        if miner.hotkey == validator_hotkey or (not miner.axon and local_url is None):
            continue
        if getattr(miner, "coldkey", None) == getattr(me, "coldkey", None):
            continue  # owner-associated miners have their emissions burned
        try:
            if status["phase"] == "commit":
                if store.has_commit(status["epoch"], miner.hotkey):
                    continue
                body = await query_miner(http, wallet, miner, "/commit", status["epoch"], nonces, validator_hotkey, local_url)
                if body.get("epoch") != status["epoch"] or body.get("miner_hotkey") != miner.hotkey:
                    raise ValueError("commit reply identity mismatch")
                store.commit(status["epoch"], miner.hotkey, body["digest"], status["block"], status["commit_start"], status["commit_end"])
            else:
                if (not store.has_commit(status["epoch"], miner.hotkey)
                        or store.has_reveal(status["epoch"], miner.hotkey)):
                    continue
                body = await query_miner(http, wallet, miner, "/reveal", status["epoch"], nonces, validator_hotkey, local_url)
                payload = body["submission"]
                if body.get("epoch") != status["epoch"] or payload.get("miner_hotkey") != miner.hotkey:
                    raise ValueError("reveal reply identity mismatch")
                submission = Submission(status["epoch"], miner.hotkey, tuple(payload["band_ppm"]),
                                        tuple(Forecast(**item) for item in payload["forecasts"]))
                store.reveal(submission, bytes.fromhex(body["salt_hex"]), status["block"], status["reveal_start"], status["reveal_end"])
            accepted += 1
        except (ValueError, KeyError, httpx.HTTPError, bt.http_auth.AuthError) as exc:
            print(json.dumps({"epoch": status["epoch"], "miner": miner.hotkey, "error": str(exc)}))
    return {"epoch": status["epoch"], "phase": status["phase"], "accepted": accepted}


async def settle_ready(client, wallet, netuid, store, markets, market_rpc, evaluator):
    await confirm_submitted_weights(client, netuid, wallet.hotkey.ss58_address, markets)
    if markets.submitted_weights():
        return
    await resolve_forecasts(store, markets, market_rpc, int(time.time()))
    if evaluator is None:
        return
    for epoch in markets.pending():
        try:
            result = await settle_epoch(client, wallet, netuid, epoch, store, markets, market_rpc, evaluator)
            if result:
                print(json.dumps({"epoch": epoch, "weight_status": result["weight_status"]}))
                if result["weight_status"] == "submitted":
                    break
        except (ValueError, RuntimeError, OSError, RpcConnectionError) as exc:
            print(json.dumps({"epoch": epoch, "settlement_error": str(exc)}))


async def main():
    netuid = int(os.environ["ORBITAL_NETUID"])
    wallet = bt.Wallet(name=os.environ["BT_WALLET"], hotkey=os.environ["BT_WALLET_HOTKEY"])
    state_path = Path(os.environ["ORBITAL_STATE_PATH"])
    state_path.parent.mkdir(parents=True, exist_ok=True)
    store = CommitmentStore(state_path)
    nonces = SQLiteNonceStore(state_path)
    markets = MarketEpochStore(state_path)
    market_rpc = os.environ["ORBITAL_MARKET_RPC"]
    fork_rpc = os.getenv("ORBITAL_FORK_RPC")
    evaluator = ForkEvaluator(fork_rpc, cache_dir=state_path.with_suffix(".replays")) if fork_rpc else None
    if evaluator is None:
        print(json.dumps({"netuid": netuid, "weight_status": "awaiting_archive_rpc"}))
    schedule = EpochSchedule(360, 60, 60)
    configured = os.getenv("ORBITAL_LOCAL_MINERS", "")
    local_hotkey = os.getenv("ORBITAL_LOCAL_MINER_HOTKEY")
    if local_hotkey:
        local_port = os.getenv("ORBITAL_LOCAL_MINER_PORT", "18091")
        configured = ",".join(filter(None, (configured, f"{local_hotkey}:{local_port}")))
    local_miners = local_miner_urls(configured)
    settlement = None
    last_settlement_attempt = 0.0
    reconnect_delay = 2
    try:
        while True:
            try:
                async with bt.Subtensor(network="test") as client, httpx.AsyncClient(
                    timeout=httpx.Timeout(90, connect=10), trust_env=False,
                ) as http:
                    try:
                        while True:
                            if settlement is None or settlement.done():
                                if settlement is not None:
                                    await settlement
                                now = asyncio.get_running_loop().time()
                                if now - last_settlement_attempt >= 300:
                                    last_settlement_attempt = now
                                    settlement = asyncio.create_task(
                                        settle_ready(client, wallet, netuid, store, markets, market_rpc, evaluator)
                                    )
                            print(json.dumps(await run_once(
                                client, http, wallet, netuid, store, nonces, schedule, markets, market_rpc, local_miners,
                            )))
                            reconnect_delay = 2
                            await asyncio.sleep(12)
                    finally:
                        if settlement is not None:
                            settlement.cancel()
                            await asyncio.gather(settlement, return_exceptions=True)
                            settlement = None
            except (RpcConnectionError, OSError) as exc:
                print(json.dumps({"netuid": netuid, "phase": "reconnecting", "error": str(exc),
                                  "retry_in_seconds": reconnect_delay}))
                await asyncio.sleep(reconnect_delay)
                reconnect_delay = min(60, reconnect_delay * 2)
    finally:
        store.close()
        nonces.close()
        markets.close()


if __name__ == "__main__":
    asyncio.run(main())
