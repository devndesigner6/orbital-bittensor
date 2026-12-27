"""Fetch finalized Uniswap v3 swap events for validator evaluation."""

from __future__ import annotations

import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
MAX_BLOCKS = 2000
HISTORY_BLOCKS = 100_000
ARBITRUM_ONE = 42161
USDC_USDT0_POOL = "0xbe3ad6a5669dc0b8b12febc03608860c31e2eef6"
USDC = "0xaf88d065e77c8cc2239327c5edb3a432268e5831"
USDT0 = "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9"


def rpc(url, method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for attempt in range(4):
        request = Request(url, data=body, headers={
            "Content-Type": "application/json",
            "User-Agent": "OrbitalSubnet/1.0 (on-chain market verifier)",
        })
        try:
            with urlopen(request, timeout=30) as response:
                result = json.load(response)
            if result.get("id") != 1 or "result" not in result or result.get("error"):
                raise RuntimeError(f"invalid RPC response for {method}")
            return result["result"]
        except HTTPError as exc:
            if exc.code != 429 or attempt == 3:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("RPC retry limit reached")


def _signed(word):
    value = int(word, 16)
    return value - (1 << 256) if value >= 1 << 255 else value


def verify_real_stable_market(url):
    """Verify the live Arbitrum One 0.01% v3 pool and issuer token metadata."""
    if int(rpc(url, "eth_chainId", []), 16) != ARBITRUM_ONE:
        raise ValueError("expected Arbitrum One mainnet for stablecoin market data")
    if rpc(url, "eth_getCode", [USDC_USDT0_POOL, "latest"]) == "0x":
        raise ValueError("Uniswap v3 market has no contract code")
    for selector, expected in (("0x0dfe1681", USDC), ("0xd21220a7", USDT0)):
        observed = "0x" + rpc(url, "eth_call", [{"to": USDC_USDT0_POOL, "data": selector}, "latest"])[-40:]
        if observed.lower() != expected:
            raise ValueError("Uniswap v3 pool token mismatch")
    if int(rpc(url, "eth_call", [{"to": USDC_USDT0_POOL, "data": "0xddca3f43"}, "latest"]), 16) != 100:
        raise ValueError("Uniswap v3 pool fee mismatch")
    for token in (USDC, USDT0):
        if rpc(url, "eth_getCode", [token, "latest"]) == "0x":
            raise ValueError("stablecoin has no contract code")
        if int(rpc(url, "eth_call", [{"to": token, "data": "0x313ce567"}, "latest"]), 16) != 6:
            raise ValueError("stablecoin decimal mismatch")


def decode_swap(log):
    data = log.get("data", "")
    if not isinstance(data, str) or not data.startswith("0x") or len(data) != 322:
        raise ValueError("invalid swap event")
    amount0, amount1 = _signed(data[2:66]), _signed(data[66:130])
    sqrt_price_x96 = int(data[130:194], 16)
    tick = _signed(data[258:322])
    if not (amount0 > 0 > amount1 or amount1 > 0 > amount0):
        raise ValueError("swap must contain an input and an output")
    if sqrt_price_x96 <= 0 or not -(1 << 23) <= tick < (1 << 23):
        raise ValueError("invalid Uniswap v3 price or tick")
    return {"block": int(log["blockNumber"], 16), "block_hash": log["blockHash"], "transaction_hash": log["transactionHash"], "log_index": int(log["logIndex"], 16), "amount0": str(amount0), "amount1": str(amount1), "sqrt_price_x96": str(sqrt_price_x96), "tick": tick}


def collect(url, chain_id, pool, start, end):
    if type(chain_id) is not int or chain_id <= 0 or type(start) is not int or type(end) is not int or start < 0 or end < start or end - start + 1 > HISTORY_BLOCKS:
        raise ValueError("invalid chain or block range")
    if not isinstance(pool, str) or len(pool) != 42 or not pool.startswith("0x"):
        raise ValueError("invalid pool address")
    int(pool[2:], 16)
    if int(rpc(url, "eth_chainId", []), 16) != chain_id:
        raise ValueError("RPC chain ID mismatch")
    finalized = rpc(url, "eth_getBlockByNumber", ["finalized", False])
    if not isinstance(finalized, dict) or end > int(finalized["number"], 16):
        raise ValueError("requested block range is not finalized")
    end_block = rpc(url, "eth_getBlockByNumber", [hex(end), False])
    if not isinstance(end_block, dict) or not end_block.get("hash"):
        raise ValueError("end block is unavailable")
    swaps = []
    for first in range(start, end + 1, MAX_BLOCKS):
        last = min(end, first + MAX_BLOCKS - 1)
        logs = rpc(url, "eth_getLogs", [{"address": pool, "topics": [SWAP_TOPIC], "fromBlock": hex(first), "toBlock": hex(last)}])
        if not isinstance(logs, list):
            raise ValueError("RPC logs are unavailable")
        for event in logs:
            if event.get("removed") or event.get("address", "").lower() != pool.lower() or not event.get("topics") or event["topics"][0].lower() != SWAP_TOPIC:
                raise ValueError("unexpected event")
            swap = decode_swap(event)
            if not first <= swap["block"] <= last:
                raise ValueError("event outside requested range")
            swaps.append(swap)
    if end - start + 1 > MAX_BLOCKS:
        current = rpc(url, "eth_getBlockByNumber", [hex(end), False])
        if not isinstance(current, dict) or current.get("hash") != end_block["hash"]:
            raise ValueError("market block changed during collection")
    swaps.sort(key=lambda event: (event["block"], event["log_index"]))
    if len({(event["transaction_hash"], event["log_index"]) for event in swaps}) != len(swaps):
        raise ValueError("duplicate swap event")
    return {"chain_id": chain_id, "pool": pool.lower(), "from_block": start, "to_block": end, "to_block_hash": end_block["hash"], "swaps": swaps}


def collect_history(url, end, blocks=HISTORY_BLOCKS):
    """Read a finalized history in provider-sized chunks, pinned to one head."""
    if type(end) is not int or type(blocks) is not int or end < 0 or not 1 <= blocks <= HISTORY_BLOCKS:
        raise ValueError("invalid history window")
    start = max(0, end - blocks + 1)
    return collect(url, ARBITRUM_ONE, USDC_USDT0_POOL, start, end)["swaps"]
