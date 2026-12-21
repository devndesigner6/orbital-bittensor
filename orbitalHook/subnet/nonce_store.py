"""SQLite replay protection for Bittensor btauth/1 HTTP requests."""

import sqlite3
import threading
import time


class SQLiteNonceStore:
    def __init__(self, path, retention_seconds=60):
        if type(retention_seconds) is not int or retention_seconds < 12:
            raise ValueError("nonce retention must cover the authentication window")
        self.retention_ns = retention_seconds * 1_000_000_000
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS auth_nonces (hotkey TEXT NOT NULL, nonce_ns INTEGER NOT NULL, PRIMARY KEY(hotkey, nonce_ns))")
        self.db.commit()
        self.lock = threading.Lock()

    def check_and_store(self, hotkey_ss58: str, nonce_ns: int) -> bool:
        if not isinstance(hotkey_ss58, str) or not hotkey_ss58 or type(nonce_ns) is not int or nonce_ns < 0:
            return False
        with self.lock, self.db:
            self.db.execute("DELETE FROM auth_nonces WHERE nonce_ns < ?", (time.time_ns() - self.retention_ns,))
            cursor = self.db.execute("INSERT OR IGNORE INTO auth_nonces VALUES (?, ?)", (hotkey_ss58, nonce_ns))
            return cursor.rowcount == 1

    def close(self):
        self.db.close()
