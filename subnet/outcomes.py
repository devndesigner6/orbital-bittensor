"""Pin real market blocks before and after each Bittensor observation phase."""

import json
import sqlite3
from fractions import Fraction

from market import ARBITRUM_ONE, MAX_BLOCKS, SWAP_TOPIC, USDC_USDT0_POOL, collect, decode_swap, rpc, verify_real_stable_market

FORECAST_SECONDS = 7 * 24 * 60 * 60


class MarketEpochStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS market_epochs (epoch INTEGER PRIMARY KEY, start_block INTEGER NOT NULL, start_hash TEXT NOT NULL, end_block INTEGER, end_hash TEXT, result_json TEXT, weight_block_hash TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS forecast_starts (epoch INTEGER PRIMARY KEY, timestamp INTEGER NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS forecast_results (epoch INTEGER PRIMARY KEY, end_block INTEGER NOT NULL, end_hash TEXT NOT NULL, skills_json TEXT NOT NULL)")
        self.db.commit()

    def start(self, epoch, block, block_hash, timestamp=None):
        if type(epoch) is not int or epoch < 0 or type(block) is not int or block < 0 or not isinstance(block_hash, str) or len(block_hash) != 66:
            raise ValueError("invalid start snapshot")
        if timestamp is not None and (type(timestamp) is not int or timestamp <= 0):
            raise ValueError("invalid forecast start timestamp")
        with self.db:
            changed = self.db.execute("INSERT OR IGNORE INTO market_epochs (epoch, start_block, start_hash) VALUES (?, ?, ?)", (epoch, block, block_hash)).rowcount
            if not changed:
                existing = self.get(epoch)
                if existing["start_block"] != block or existing["start_hash"].lower() != block_hash.lower():
                    raise ValueError("conflicting start snapshot")
            if timestamp is not None:
                self.db.execute("INSERT OR IGNORE INTO forecast_starts VALUES (?, ?)", (epoch, timestamp))
                stored = self.db.execute("SELECT timestamp FROM forecast_starts WHERE epoch = ?", (epoch,)).fetchone()[0]
                if stored != timestamp:
                    raise ValueError("conflicting forecast start timestamp")

    def end(self, epoch, block, block_hash):
        if type(block) is not int or block < 0 or not isinstance(block_hash, str) or len(block_hash) != 66:
            raise ValueError("invalid end snapshot")
        with self.db:
            changed = self.db.execute("UPDATE market_epochs SET end_block = ?, end_hash = ? WHERE epoch = ? AND end_block IS NULL AND start_block < ?",
                                      (block, block_hash, epoch, block)).rowcount
        if not changed:
            existing = self.get(epoch)
            if existing is None or existing["end_block"] != block or existing["end_hash"].lower() != block_hash.lower():
                raise ValueError("missing start or conflicting end snapshot")

    def get(self, epoch):
        row = self.db.execute("SELECT start_block, start_hash, end_block, end_hash, result_json, weight_block_hash FROM market_epochs WHERE epoch = ?", (epoch,)).fetchone()
        if row is None:
            return None
        return dict(zip(("start_block", "start_hash", "end_block", "end_hash", "result_json", "weight_block_hash"), row))

    def finish(self, epoch, result, weight_block_hash):
        with self.db:
            changed = self.db.execute("UPDATE market_epochs SET result_json = ?, weight_block_hash = ? WHERE epoch = ? AND end_block IS NOT NULL AND result_json IS NULL",
                                      (json.dumps(result, sort_keys=True, separators=(",", ":")), weight_block_hash, epoch)).rowcount
        if changed != 1:
            raise ValueError("market epoch already resolved or incomplete")

    def pending(self):
        return [row[0] for row in self.db.execute(
            "SELECT epoch FROM market_epochs WHERE end_block IS NOT NULL AND result_json IS NULL ORDER BY epoch"
        )]

    def missed_closures(self, before_epoch):
        return [row[0] for row in self.db.execute(
            "SELECT m.epoch FROM market_epochs m JOIN reveals r ON r.epoch = m.epoch "
            "WHERE m.epoch < ? AND m.end_block IS NULL GROUP BY m.epoch "
            "HAVING COUNT(*) >= 2 ORDER BY m.epoch DESC LIMIT 8",
            (before_epoch,),
        )]

    def pending_forecasts(self, market_timestamp):
        rows = self.db.execute(
            "SELECT starts.epoch FROM forecast_starts AS starts "
            "LEFT JOIN forecast_results AS results ON results.epoch = starts.epoch "
            "WHERE results.epoch IS NULL AND starts.timestamp + ? <= ? "
            "AND EXISTS (SELECT 1 FROM reveals WHERE reveals.epoch = starts.epoch) ORDER BY starts.epoch LIMIT 8",
            (FORECAST_SECONDS, market_timestamp),
        )
        return [row[0] for row in rows]

    def record_forecast(self, epoch, end_block, end_hash, skills):
        with self.db:
            self.db.execute(
                "INSERT INTO forecast_results VALUES (?, ?, ?, ?)",
                (epoch, end_block, end_hash, json.dumps({key: str(value) for key, value in skills.items()}, sort_keys=True)),
            )

    def submitted_weights(self):
        return [(epoch, block_hash, json.loads(raw)) for epoch, block_hash, raw in self.db.execute(
            "SELECT epoch, weight_block_hash, result_json FROM market_epochs WHERE weight_block_hash IS NOT NULL "
            "AND json_extract(result_json, '$.weight_status') = 'submitted' ORDER BY epoch"
        )]

    def confirm_weights(self, epoch, verified_block, applied_row):
        with self.db:
            result = json.loads(self.get(epoch)["result_json"])
            if result["weight_status"] != "submitted":
                raise ValueError("weights are not awaiting confirmation")
            result.update(weight_status="applied", weight_verified_block=verified_block, applied_weights=applied_row)
            self.db.execute("UPDATE market_epochs SET result_json = ? WHERE epoch = ?",
                            (json.dumps(result, sort_keys=True, separators=(",", ":")), epoch))

    def forecast_history(self, miner, before_epoch, market_block):
        rows = self.db.execute(
            "SELECT skills_json FROM forecast_results WHERE epoch < ? AND end_block <= ? ORDER BY epoch DESC",
            (before_epoch, market_block),
        )
        skills = []
        for (raw,) in rows:
            results = json.loads(raw)
            if miner in results:
                skills.append(Fraction(results[miner]))
                if len(skills) == 8:
                    break
        return skills

    def close(self):
        self.db.close()


def market_head(url, tag="finalized", include_timestamp=False):
    if int(rpc(url, "eth_chainId", []), 16) != ARBITRUM_ONE:
        raise ValueError("market RPC must be Arbitrum One")
    block = rpc(url, "eth_getBlockByNumber", [tag, False])
    if not isinstance(block, dict) or not block.get("hash"):
        raise ValueError("finalized market head unavailable")
    head = int(block["number"], 16), block["hash"]
    return (*head, int(block["timestamp"], 16)) if include_timestamp else head


def finalized_head(url):
    return market_head(url)


def market_at(url, timestamp):
    """Return the latest finalized Arbitrum block at or before a fixed boundary."""
    if int(rpc(url, "eth_chainId", []), 16) != ARBITRUM_ONE:
        raise ValueError("market RPC must be Arbitrum One")
    head = rpc(url, "eth_getBlockByNumber", ["finalized", False])
    if int(head["timestamp"], 16) <= timestamp:
        return None
    high = int(head["number"], 16)
    step = 512
    while True:
        low = max(0, high - step)
        lower = rpc(url, "eth_getBlockByNumber", [hex(low), False])
        if int(lower["timestamp"], 16) <= timestamp:
            break
        if low == 0:
            raise ValueError("market boundary predates Arbitrum")
        high, step = low, step * 2
    while high - low > 1:
        mid = (low + high) // 2
        block = rpc(url, "eth_getBlockByNumber", [hex(mid), False])
        if int(block["timestamp"], 16) <= timestamp:
            low, lower = mid, block
        else:
            high = mid
    return low, lower["hash"], int(lower["timestamp"], 16)


def forecast_window(url, start, start_hash, initial_price):
    """Resolve the exact seven-day window once its closing block is finalized."""
    if type(initial_price) is not int or initial_price <= 0:
        raise ValueError("invalid starting swap price")
    origin = rpc(url, "eth_getBlockByNumber", [hex(start), False])
    if origin["hash"].lower() != start_hash.lower():
        raise ValueError("forecast start block hash changed")
    target = int(origin["timestamp"], 16) + FORECAST_SECONDS
    final = rpc(url, "eth_getBlockByNumber", ["finalized", False])
    if int(final["timestamp"], 16) <= target:
        return None
    low, high = start, int(final["number"], 16)
    while high - low > 1:
        mid = (low + high) // 2
        block = rpc(url, "eth_getBlockByNumber", [hex(mid), False])
        if int(block["timestamp"], 16) <= target:
            low = mid
        else:
            high = mid
    end = rpc(url, "eth_getBlockByNumber", [hex(low), False])
    swaps = []
    # This pair trades infrequently. Larger windows reduce round trips, with
    # smaller ranges retained for providers that enforce lower log limits.
    cursor, chunk = start + 1, 50_000
    while cursor <= low:
        upper = min(low, cursor + chunk - 1)
        try:
            events = rpc(url, "eth_getLogs", [{"address": USDC_USDT0_POOL, "topics": [SWAP_TOPIC],
                                               "fromBlock": hex(cursor), "toBlock": hex(upper)}])
        except (RuntimeError, OSError):
            if chunk <= MAX_BLOCKS:
                raise
            chunk = max(MAX_BLOCKS, chunk // 2)
            continue
        for event in events:
            if event.get("removed") or event["address"].lower() != USDC_USDT0_POOL or event["topics"][0].lower() != SWAP_TOPIC:
                raise ValueError("unexpected forecast market log")
            swap = decode_swap(event)
            if not cursor <= swap["block"] <= upper:
                raise ValueError("forecast market log is outside its requested range")
            swaps.append(swap)
        cursor = upper + 1
    if len({(swap["transaction_hash"], swap["log_index"]) for swap in swaps}) != len(swaps):
        raise ValueError("duplicate forecast market log")
    return {"end_block": low, "end_hash": end["hash"], "target_timestamp": target,
            "observations": len(swaps), "prices": [initial_price, *(int(s["sqrt_price_x96"]) for s in swaps)]}


def collect_pinned(url, start_block, start_hash, end_block, end_hash):
    """Collect every finalized trade, checking both pinned boundary hashes."""
    verify_real_stable_market(url)
    if type(start_block) is not int or type(end_block) is not int or end_block <= start_block:
        raise ValueError("invalid market observation interval")
    if end_block - start_block > 50_000:
        raise ValueError("market observation interval exceeds audit limit")
    for number, expected in ((start_block, start_hash), (end_block, end_hash)):
        block = rpc(url, "eth_getBlockByNumber", [hex(number), False])
        if not isinstance(block, dict) or block.get("hash", "").lower() != expected.lower():
            raise ValueError("market snapshot hash mismatch")
    result = collect(url, ARBITRUM_ONE, USDC_USDT0_POOL, start_block + 1, end_block)
    if result["to_block_hash"].lower() != end_hash.lower():
        raise ValueError("market snapshot hash mismatch")
    return result["swaps"]
