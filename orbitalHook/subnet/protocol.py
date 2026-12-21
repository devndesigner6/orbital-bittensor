"""Canonical Bittensor miner submissions for Orbital's liquidity bands."""

from dataclasses import dataclass
from hashlib import sha256
import hmac
import json

PPM = 1_000_000
BAND_COUNT = 31


@dataclass(frozen=True, order=True)
class Forecast:
    asset: str
    threshold_bps: int
    probability_ppm: int

    def __post_init__(self):
        if not isinstance(self.asset, str) or not self.asset.isascii() or not self.asset.isalnum() or not self.asset.isupper():
            raise ValueError("asset must be an uppercase ASCII symbol")
        if type(self.threshold_bps) is not int or not 1 <= self.threshold_bps <= 10_000:
            raise ValueError("invalid depeg threshold")
        if type(self.probability_ppm) is not int or not 0 <= self.probability_ppm <= PPM:
            raise ValueError("invalid forecast probability")


@dataclass(frozen=True)
class Submission:
    epoch: int
    miner_hotkey: str
    band_ppm: tuple[int, ...]
    forecasts: tuple[Forecast, ...]

    def __post_init__(self):
        if type(self.epoch) is not int or self.epoch < 0 or not isinstance(self.miner_hotkey, str) or not self.miner_hotkey:
            raise ValueError("invalid epoch or miner")
        if not isinstance(self.band_ppm, tuple) or len(self.band_ppm) != BAND_COUNT:
            raise ValueError("exactly 31 immutable band allocations required")
        if any(type(value) is not int or value < 0 for value in self.band_ppm) or sum(self.band_ppm) != PPM:
            raise ValueError("band allocations must sum to 1000000 ppm")
        if not isinstance(self.forecasts, tuple) or any(not isinstance(f, Forecast) for f in self.forecasts):
            raise ValueError("forecasts must be immutable")
        keys = [(f.asset, f.threshold_bps) for f in self.forecasts]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate forecast")

    def canonical_bytes(self):
        payload = {"version": 1, "epoch": self.epoch, "miner_hotkey": self.miner_hotkey, "band_ppm": self.band_ppm, "forecasts": [{"asset": f.asset, "threshold_bps": f.threshold_bps, "probability_ppm": f.probability_ppm} for f in sorted(self.forecasts)]}
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")

    def commitment(self, salt):
        if not isinstance(salt, bytes) or len(salt) != 32:
            raise ValueError("a 32-byte cryptographic salt is required")
        return sha256(b"orbital/subnet/commit/v1\0" + salt + self.canonical_bytes()).hexdigest()


def verify_reveal(submission, salt, digest):
    return isinstance(digest, str) and len(digest) == 64 and hmac.compare_digest(submission.commitment(salt), digest.lower())
