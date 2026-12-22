"""Orbital Bittensor v11 miner axon: authenticated commit and reveal routes.

Run only with an actual registered Bittensor testnet hotkey. The market input
is finalized Arbitrum One USDC/USDT0 flow verified by ``market.py``.
"""

from __future__ import annotations

import asyncio
import json
import os

import bittensor as bt
from fastapi import FastAPI, HTTPException, Request, Response

from epochs import EpochSchedule
from market import collect_history, rpc, verify_real_stable_market
from miner_state import MinerState
from nonce_store import SQLiteNonceStore
from protocol import Forecast, Submission
from strategy import choose_submission


def create_miner_app(wallet, netuid, market_rpc, state_path, strategy="baseline"):
    if type(netuid) is not int or netuid <= 0:
        raise ValueError("a registered testnet netuid is required")
    me = wallet.hotkey.ss58_address
    state = MinerState(state_path)
    nonces = SQLiteNonceStore(state_path)
    schedule = EpochSchedule(360, 60, 60)
    app = FastAPI(title="Orbital subnet miner")

    async def chain_context(validator_hotkey):
        async with bt.Subtensor(network="test") as chain:
            graph = await chain.subnets.metagraph(netuid)
            miner = graph.by_hotkey(me)
            validator = graph.by_hotkey(validator_hotkey)
            if miner is None or validator is None or not validator.validator_permit:
                raise HTTPException(status_code=403, detail="registered miner and permitted validator required")
            return schedule.at(await chain.block())

    async def authenticated(request):
        target = request.scope["raw_path"].decode("ascii")
        if request.scope["query_string"]:
            target += "?" + request.scope["query_string"].decode("ascii")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise HTTPException(status_code=413, detail="epoch request exceeds 4 KiB")
            raw.extend(chunk)
        payload = bytes(raw)
        try:
            caller = bt.http_auth.verify(
                request.headers, payload, method=request.method,
                path=target, self_hotkey_ss58=me,
                expected_crypto_type=bt.CRYPTO_SR25519, nonce_store=nonces,
            )
        except bt.http_auth.AuthError as exc:
            raise HTTPException(status_code=401, detail="invalid Bittensor request signature") from exc
        return caller, await chain_context(caller.hotkey_ss58), payload

    def signed_result(caller, path, payload):
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        headers = bt.http_auth.sign(wallet, method="POST", path=path, body=raw, receiver_ss58=caller.hotkey_ss58)
        return Response(content=raw, media_type="application/json", headers=headers)

    @app.get("/health")
    async def health():
        async with bt.Subtensor(network="test") as chain:
            graph = await chain.subnets.metagraph(netuid)
            registered = graph.by_hotkey(me) is not None
            return {"network": "test", "netuid": netuid, "hotkey": me, "registered": registered, "block": await chain.block()}

    @app.post("/commit")
    async def commit(request: Request):
        caller, status, payload = await authenticated(request)
        if status["phase"] != "commit":
            raise HTTPException(status_code=409, detail="commit window closed")
        try:
            body = json.loads(payload)
            if type(body) is not dict or set(body) != {"epoch"} or type(body["epoch"]) is not int or body["epoch"] != status["epoch"]:
                raise ValueError("invalid epoch challenge")
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        epoch = status["epoch"]
        try:
            serialized, salt_hex, _, _ = state.get(epoch)
            saved = json.loads(serialized)
            proposal = Submission(epoch, me, tuple(saved["band_ppm"]), tuple(Forecast(**item) for item in saved["forecasts"]))
            salt = bytes.fromhex(salt_hex)
        except ValueError as exc:
            if str(exc) != "no committed proposal for this epoch":
                raise
            try:
                await asyncio.to_thread(verify_real_stable_market, market_rpc)
                finalized = await asyncio.to_thread(rpc, market_rpc, "eth_getBlockByNumber", ["finalized", False])
                end = int(finalized["number"], 16)
                swaps = await asyncio.to_thread(collect_history, market_rpc, end)
                proposal = choose_submission(epoch, me, swaps, 6, 6, "USDCUSDT0", mode=strategy)
                salt = os.urandom(32)
                state.save(epoch, proposal, salt, end, finalized["hash"])
            except (OSError, ValueError, RuntimeError) as market_error:
                raise HTTPException(status_code=503, detail=f"verified market data unavailable: {market_error}") from market_error
        return signed_result(caller, "/commit-result", {"epoch": epoch, "digest": proposal.commitment(salt), "miner_hotkey": me})

    @app.post("/reveal")
    async def reveal(request: Request):
        caller, status, payload = await authenticated(request)
        if status["phase"] != "reveal":
            raise HTTPException(status_code=409, detail="reveal window closed")
        try:
            body = json.loads(payload)
            if type(body) is not dict or set(body) != {"epoch"} or type(body["epoch"]) is not int or body["epoch"] != status["epoch"]:
                raise ValueError("invalid epoch challenge")
            serialized, salt_hex, _, _ = state.get(status["epoch"])
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        proposal = json.loads(serialized)
        return signed_result(caller, "/reveal-result", {"epoch": status["epoch"], "submission": proposal, "salt_hex": salt_hex})

    @app.on_event("shutdown")
    async def shutdown():
        state.close()
        nonces.close()

    return app


def testnet_app():
    wallet = bt.Wallet(name=os.environ["BT_WALLET"], hotkey=os.environ["BT_WALLET_HOTKEY"])
    return create_miner_app(wallet, int(os.environ["ORBITAL_NETUID"]),
                            os.environ["ORBITAL_MARKET_RPC"], os.environ["ORBITAL_STATE_PATH"],
                            os.getenv("ORBITAL_MINER_STRATEGY", "baseline"))
