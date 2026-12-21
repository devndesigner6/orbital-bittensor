"""Persistent, private pre-reveal miner proposals."""

import os
from pathlib import Path
import sqlite3


class MinerState:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS proposals (epoch INTEGER PRIMARY KEY, submission TEXT NOT NULL, salt_hex TEXT NOT NULL, market_end_block INTEGER NOT NULL, market_end_hash TEXT NOT NULL)")
        self.db.commit()
        if os.name != "nt":
            os.chmod(path, 0o600)

    def save(self, epoch, submission, salt, market_end_block, market_end_hash):
        with self.db:
            self.db.execute("INSERT INTO proposals VALUES (?, ?, ?, ?, ?)",
                            (epoch, submission.canonical_bytes().decode("ascii"), salt.hex(), market_end_block, market_end_hash))

    def get(self, epoch):
        row = self.db.execute("SELECT submission, salt_hex, market_end_block, market_end_hash FROM proposals WHERE epoch = ?", (epoch,)).fetchone()
        if row is None:
            raise ValueError("no committed proposal for this epoch")
        return row

    def close(self):
        self.db.close()
