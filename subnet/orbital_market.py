"""Read finalized Orbital hook swaps with verified asset-index metadata.

The source registry is a configuration input, not proof that an issuer is real.
Call ``verify_deployment`` against the same RPC before consuming its events.
"""

from __future__ import annotations

import json
from pathlib import Path

from market import rpc

SWAP_TOPIC = "0x2e70c5e6f88f1e3ad36741271d9999da4f8e7b41a532f85d096e59f13ae8e116"
MAX_BLOCKS = 2000
DECIMALS_SELECTOR = "0x313ce567"
ASSET_AT_SELECTOR = "0x5b39aa9c"  # cast sig 'assetAt(uint8)'


def _address(value):
    if not isinstance(value, str) or len(value) != 42 or not value.startswith("0x"):
        raise ValueError("invalid EVM address")
    int(value[2:], 16)
    return value.lower()


def load_deployment(registry_path: str | Path, chain_id: int):
    if type(chain_id) is not int or chain_id <= 0:
        raise ValueError("invalid chain ID")
    registry = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    record = registry.get(str(chain_id))
    if not isinstance(record, dict):
        raise ValueError("chain missing from Orbital deployments")
    assets = record.get("assets")
    if not isinstance(assets, dict) or len(assets) < 2:
        raise ValueError("invalid asset registry")
    ordered = [None] * len(assets)
    for symbol, asset in assets.items():
        if not isinstance(symbol, str) or not symbol or not isinstance(asset, dict):
            raise ValueError("invalid asset metadata")
        index, decimals = asset.get("index"), asset.get("decimals")
        if type(index) is not int or not 0 <= index < len(assets) or ordered[index] is not None:
            raise ValueError("asset indices must be unique and contiguous")
        if type(decimals) is not int or not 0 <= decimals <= 36:
            raise ValueError("invalid asset decimals")
        ordered[index] = {"symbol": symbol, "address": _address(asset.get("address")), "decimals": decimals}
    if [a["address"] for a in ordered] != sorted(a["address"] for a in ordered):
        raise ValueError("asset indices do not match hook address order")
    if len({a["address"] for a in ordered}) != len(ordered):
        raise ValueError("duplicate asset address")
    block = record.get("deployBlock")
    if type(block) is not int or block < 0:
        raise ValueError("invalid deployment block")
    return {"chain_id": chain_id, "rpc": record["rpc"], "hook": _address(record["orbitalHook"]), "deploy_block": block, "assets": ordered}


def verify_deployment(deployment, rpc_url=None):
    """Check chain identity, deployed code, hook assetAt and ERC20 decimals."""
    url = rpc_url or deployment["rpc"]
    if int(rpc(url, "eth_chainId", []), 16) != deployment["chain_id"]:
        raise ValueError("RPC chain ID mismatch")
    hook = deployment["hook"]
    if rpc(url, "eth_getCode", [hook, "latest"]) == "0x":
        raise ValueError("Orbital hook has no bytecode")
    for index, asset in enumerate(deployment["assets"]):
        token = asset["address"]
        if rpc(url, "eth_getCode", [token, "latest"]) == "0x":
            raise ValueError(f"asset {index} has no bytecode")
        observed = int(rpc(url, "eth_call", [{"to": token, "data": DECIMALS_SELECTOR}, "latest"]), 16)
        if observed != asset["decimals"]:
            raise ValueError(f"asset {index} decimals mismatch")
        encoded_index = format(index, "064x")
        observed_address = _address("0x" + rpc(url, "eth_call", [{"to": hook, "data": ASSET_AT_SELECTOR + encoded_index}, "latest"])[-40:])
        if observed_address != token:
            raise ValueError(f"asset {index} address mismatch")


def decode_orbital_swap(log, assets):
    topics, data = log.get("topics"), log.get("data")
    if not isinstance(topics, list) or len(topics) != 2 or topics[0].lower() != SWAP_TOPIC:
        raise ValueError("invalid Orbital Swap topics")
    if not isinstance(data, str) or not data.startswith("0x") or len(data) != 258:
        raise ValueError("invalid Orbital Swap data")
    words = [int(data[2 + i * 64:66 + i * 64], 16) for i in range(4)]
    asset_in, asset_out, amount_in, amount_out = words
    if asset_in >= len(assets) or asset_out >= len(assets) or asset_in == asset_out or amount_in == 0 or amount_out == 0:
        raise ValueError("invalid Orbital swap amounts or indices")
    if not isinstance(topics[1], str) or len(topics[1]) != 66 or not topics[1].startswith("0x") or int(topics[1][2:26], 16) != 0:
        raise ValueError("invalid indexed swap sender")
    sender = _address("0x" + topics[1][-40:])
    return {
        "block": int(log["blockNumber"], 16),
        "block_hash": log["blockHash"],
        "transaction_hash": log["transactionHash"],
        "log_index": int(log["logIndex"], 16),
        "sender": sender,
        "asset_in": assets[asset_in]["symbol"],
        "asset_out": assets[asset_out]["symbol"],
        "amount_in_raw": str(amount_in),
        "amount_out_raw": str(amount_out),
        "amount_in_decimals": assets[asset_in]["decimals"],
        "amount_out_decimals": assets[asset_out]["decimals"],
    }


def collect_orbital_swaps(deployment, start: int, end: int, rpc_url=None):
    if any(type(x) is not int for x in (start, end)) or start < deployment["deploy_block"] or end < start or end - start + 1 > MAX_BLOCKS:
        raise ValueError("invalid Orbital block range")
    url = rpc_url or deployment["rpc"]
    verify_deployment(deployment, url)
    finalized = rpc(url, "eth_getBlockByNumber", ["finalized", False])
    if not isinstance(finalized, dict) or end > int(finalized["number"], 16):
        raise ValueError("requested range is not finalized")
    end_block = rpc(url, "eth_getBlockByNumber", [hex(end), False])
    if not isinstance(end_block, dict) or not end_block.get("hash"):
        raise ValueError("end block unavailable")
    logs = rpc(url, "eth_getLogs", [{"address": deployment["hook"], "topics": [SWAP_TOPIC], "fromBlock": hex(start), "toBlock": hex(end)}])
    if not isinstance(logs, list):
        raise ValueError("invalid logs response")
    decoded = []
    for event in logs:
        if event.get("removed") or _address(event.get("address")) != deployment["hook"]:
            raise ValueError("unexpected Orbital event")
        item = decode_orbital_swap(event, deployment["assets"])
        if not start <= item["block"] <= end:
            raise ValueError("event outside requested range")
        decoded.append(item)
    decoded.sort(key=lambda item: (item["block"], item["log_index"]))
    if len({(item["transaction_hash"], item["log_index"]) for item in decoded}) != len(decoded):
        raise ValueError("duplicate Orbital event")
    return {"chain_id": deployment["chain_id"], "hook": deployment["hook"], "from_block": start, "to_block": end, "to_block_hash": end_block["hash"], "swaps": decoded}
