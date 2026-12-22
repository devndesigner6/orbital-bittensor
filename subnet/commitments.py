"""Persistent validator-side commitments with explicit chain-block windows."""

import re
import sqlite3

from protocol import verify_reveal


class CommitmentStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS commits (epoch INTEGER NOT NULL, miner TEXT NOT NULL, digest TEXT NOT NULL, block INTEGER, PRIMARY KEY(epoch, miner))")
        if "block" not in {row[1] for row in self.db.execute("PRAGMA table_info(commits)")}:
            self.db.execute("ALTER TABLE commits ADD COLUMN block INTEGER")
        self.db.execute("CREATE TABLE IF NOT EXISTS reveals (epoch INTEGER NOT NULL, miner TEXT NOT NULL, submission TEXT NOT NULL, salt TEXT NOT NULL, block INTEGER NOT NULL, PRIMARY KEY(epoch, miner))")
        self.db.commit()

    def commit(self, epoch, miner, digest, block, commit_start, commit_end):
        if type(epoch) is not int or epoch < 0 or not isinstance(miner, str) or not miner:
            raise ValueError("invalid epoch or miner")
        if any(type(x) is not int or x < 0 for x in (block, commit_start, commit_end)) or commit_start > commit_end or not commit_start <= block <= commit_end:
            raise ValueError("commit window is closed")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("invalid commitment digest")
        try:
            with self.db:
                self.db.execute("INSERT INTO commits (epoch, miner, digest, block) VALUES (?, ?, ?, ?)", (epoch, miner, digest, block))
        except sqlite3.IntegrityError as exc:
            raise ValueError("miner already committed for this epoch") from exc

    def verify(self, submission, salt, block, reveal_start, reveal_end):
        if any(type(x) is not int or x < 0 for x in (block, reveal_start, reveal_end)) or reveal_start > reveal_end or not reveal_start <= block <= reveal_end:
            raise ValueError("reveal window is closed")
        row = self.db.execute("SELECT digest FROM commits WHERE epoch = ? AND miner = ?", (submission.epoch, submission.miner_hotkey)).fetchone()
        return row is not None and verify_reveal(submission, salt, row[0])

    def reveal(self, submission, salt, block, reveal_start, reveal_end):
        if not self.verify(submission, salt, block, reveal_start, reveal_end):
            raise ValueError("reveal does not match a timely commitment")
        try:
            with self.db:
                self.db.execute("INSERT INTO reveals VALUES (?, ?, ?, ?, ?)",
                                (submission.epoch, submission.miner_hotkey, submission.canonical_bytes().decode("ascii"), salt.hex(), block))
        except sqlite3.IntegrityError as exc:
            raise ValueError("miner already revealed for this epoch") from exc

    def has_commit(self, epoch, miner):
        return self.db.execute("SELECT 1 FROM commits WHERE epoch = ? AND miner = ?", (epoch, miner)).fetchone() is not None

    def commit_block(self, epoch, miner):
        row = self.db.execute("SELECT block FROM commits WHERE epoch = ? AND miner = ?", (epoch, miner)).fetchone()
        return row[0] if row else None

    def has_reveal(self, epoch, miner):
        return self.db.execute("SELECT 1 FROM reveals WHERE epoch = ? AND miner = ?", (epoch, miner)).fetchone() is not None

    def revealed(self, epoch):
        return self.db.execute("SELECT miner, submission, salt, block FROM reveals WHERE epoch = ? ORDER BY miner", (epoch,)).fetchall()

    def close(self):
        self.db.close()
