"""Bittensor testnet validator: discover Orbital miners and verify signed replies.

The worker records commitments and reveals. Weight submission is deliberately
separate so it cannot run before a finalized, independently checked outcome.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
from pathlib import Path

import bittensor as bt
import httpx
from bittensor.result import RpcConnectionError

from commitments import CommitmentStore
from epochs import EpochSchedule
from fork_evaluation import ForkEvaluator
from nonce_store import SQLiteNonceStore
from outcomes import MarketEpochStore, market_head
from protocol import Forecast, Submission
from settlement import settle_epoch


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


async def run_once(client, http, wallet, netuid, store, nonces, schedule, markets, market_rpc, local_miner=None):
    graph = await client.subnets.metagraph(netuid)
    validator_hotkey = wallet.hotkey.ss58_address
    me = graph.by_hotkey(validator_hotkey)
    if me is None:
        raise ValueError("validator hotkey is not registered on the testnet subnet")
    if not me.validator_permit:
        return {"netuid": netuid, "phase": "waiting_for_validator_permit", "accepted": 0}
    status = schedule.at(await client.block())
    if status["phase"] == "observe":
        if status["block"] <= status["observe_start"] + 2 and markets.get(status["epoch"]) is None:
            market_block, market_hash, timestamp = await asyncio.to_thread(market_head, market_rpc, "latest", True)
            markets.start(status["epoch"], market_block, market_hash, timestamp)
        return {"epoch": status["epoch"], "phase": "observe", "accepted": 0}
    if status["phase"] == "commit" and status["epoch"] > 0 and status["block"] <= status["commit_start"] + 2:
        previous = markets.get(status["epoch"] - 1)
        if previous is not None and previous["end_block"] is None:
            market_block, market_hash = await asyncio.to_thread(market_head, market_rpc, "latest")
            markets.end(status["epoch"] - 1, market_block, market_hash)
    accepted = 0
    for miner in graph.neurons:
        local_url = local_miner[1] if local_miner and miner.hotkey == local_miner[0] else None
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
                if store.has_reveal(status["epoch"], miner.hotkey):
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
    for epoch in markets.pending():
        try:
            result = await settle_epoch(client, wallet, netuid, epoch, store, markets, market_rpc, evaluator)
            if result:
                print(json.dumps({"epoch": epoch, "weight_status": result["weight_status"]}))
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
    evaluator = ForkEvaluator(os.getenv("ORBITAL_FORK_RPC") or market_rpc)
    schedule = EpochSchedule(360, 60, 60)
    local_miner = None
    local_hotkey = os.getenv("ORBITAL_LOCAL_MINER_HOTKEY")
    if local_hotkey:
        local_port = int(os.getenv("ORBITAL_LOCAL_MINER_PORT", "18091"))
        if not 1 <= local_port <= 65535:
            raise ValueError("invalid local miner port")
        # Keep the on-chain hotkey and all signature checks. Only the address
        # of this operator-configured miner is overridden.
        local_miner = (local_hotkey, f"http://127.0.0.1:{local_port}")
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
                                if markets.pending() and now - last_settlement_attempt >= 300:
                                    last_settlement_attempt = now
                                    settlement = asyncio.create_task(
                                        settle_ready(client, wallet, netuid, store, markets, market_rpc, evaluator)
                                    )
                            print(json.dumps(await run_once(
                                client, http, wallet, netuid, store, nonces, schedule, markets, market_rpc, local_miner,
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
