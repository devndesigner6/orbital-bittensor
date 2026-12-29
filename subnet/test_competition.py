from fractions import Fraction
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from commitments import CommitmentStore
from archive_rpc import paced_archive_rpc
from fork_evaluation import ForkEvaluator, UNIFORM_LADDER
from market import rpc
from outcomes import MarketEpochStore
from protocol import Submission
from replay_builder import build_replay, stress_replays
from scoring import blend_ladder_skills, copied_miners, rolling_forecast_skill, valid_ladder, worst_quarter
from strategy import choose_submission
from weights import rank_weights


class CompetitionTest(unittest.TestCase):
    def test_archive_proxy_forwards_reads_but_blocks_broadcasts(self):
        fees = {"baseFeePerGas": ["0x1"]}
        params = ["0x1", "0x200", []]
        with patch("archive_rpc.rpc", return_value=fees) as upstream, paced_archive_rpc("archive-url") as endpoint:
            self.assertEqual(rpc(endpoint, "eth_feeHistory", params), fees)
            with self.assertRaisesRegex(RuntimeError, "invalid RPC response"):
                rpc(endpoint, "eth_sendRawTransaction", ["0x"])
        upstream.assert_called_once_with("archive-url", "eth_feeHistory", params)

    def test_archive_reuses_only_the_same_pinned_state(self):
        cache = {}
        params = ["0x" + "1" * 40, "0x0", "0x200"]
        with patch("archive_rpc.rpc", return_value="0x1") as upstream:
            for block_hash in ("first", "first", "reorg"):
                with paced_archive_rpc("archive-url", pinned_block="0x200", block_hash=block_hash, state_reads=cache) as endpoint:
                    self.assertEqual(rpc(endpoint, "eth_getStorageAt", params), "0x1")
            self.assertEqual(upstream.call_count, 2)

    def test_market_store_recovers_only_older_competitive_windows(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            commits = CommitmentStore(path)
            markets = MarketEpochStore(path)
            try:
                for epoch, miners in ((1, ("one",)), (2, ("one", "two")), (3, ("one", "two"))):
                    markets.start(epoch, 100, "0x" + "a" * 64)
                    for miner in miners:
                        submission = Submission(epoch, miner, UNIFORM_LADDER, ())
                        salt = bytes(32)
                        commits.commit(epoch, miner, submission.commitment(salt), 10, 9, 11)
                        commits.reveal(submission, salt, 12, 12, 14)
                self.assertEqual(markets.missed_closures(3), [2])
            finally:
                markets.close()
                commits.close()

    def test_fork_result_survives_retry_with_same_pinned_inputs(self):
        with TemporaryDirectory() as directory:
            cache_dir = Path(directory)
            snapshot = {"start_block": 1, "start_hash": "0x" + "a" * 64}
            replay = {"amountIn": [1]}
            for expected_calls, price in ((1, Fraction(1)), (0, Fraction(1)), (1, Fraction(99, 100))):
                evaluator = ForkEvaluator("unused", cache_dir=cache_dir)
                report = {"metrics_usdt0_raw": {"net_value": 7}}
                with patch.object(evaluator, "run", return_value=report) as run:
                    self.assertEqual(evaluator.run_cached(UNIFORM_LADDER, snapshot, replay, price), report)
                    self.assertEqual(run.call_count, expected_calls)

    def test_stress_inputs_use_market_sizes_and_keep_scenario_provenance(self):
        swaps = [{"amount0": "2500000"}, {"amount0": "-3500000"}]
        specs = stress_replays(swaps, "0x" + "ab" * 32, 1_000_000)
        self.assertEqual(specs, stress_replays(swaps, "0x" + "ab" * 32, 1_000_000))
        self.assertNotEqual(specs, stress_replays(swaps, "0x" + "cd" * 32, 1_000_000))
        self.assertEqual(len(specs), 4)
        for replay, mark in specs:
            self.assertEqual(replay["kind"], "seeded_stress")
            self.assertEqual(replay["tx"], [None] * len(replay["amountIn"]))
            self.assertGreater(sum(replay["amountIn"]), 0)
            self.assertNotEqual(mark, 1)

    def test_history_sampling_without_largest_obeys_sample_count(self):
        swaps = [{"transaction_hash": "0x" + f"{i:064x}", "block": 2, "log_index": i,
                  "amount0": str(100 * i), "amount1": str(-99 * i)} for i in range(1, 5)]
        replay = build_replay(swaps, 1, 2, "0x" + "ab" * 32, sample=1, largest=0)
        self.assertEqual(len(replay["tx"]), 1)

    def test_scoring_uses_exact_vote_and_three_replay_sources(self):
        self.assertEqual(worst_quarter(list(map(Fraction, [10, 8, 6, 4, 2, 0, -4, -8]))), -6)
        self.assertEqual(blend_ladder_skills(Fraction(1), Fraction(0), Fraction(-1)), Fraction(-1, 10))
        self.assertEqual(rolling_forecast_skill([Fraction(1, 4), Fraction(-1, 2)]), Fraction(-1, 8))
        with self.assertRaises(ValueError):
            worst_quarter([])

    def test_band_cap_and_copy_filter_use_earliest_commit(self):
        original = (500_000, 500_000) + (0,) * 29
        copy = (499_999, 500_000, 1) + (0,) * 28
        distinct = (300_000, 500_000, 200_000) + (0,) * 28
        self.assertTrue(valid_ladder(original))
        self.assertFalse(valid_ladder((1_000_000,) + (0,) * 30))
        self.assertEqual(copied_miners([("later", 42, copy), ("earlier", 40, original), ("distinct", 43, distinct)]), {"later"})

    def test_rank_weights_keep_ties_and_exclude_zero(self):
        weights = rank_weights({0: 0.0, 2: 1.0, 5: 1.0, 9: 1.1})
        self.assertEqual(set(weights), {2, 5, 9})
        self.assertEqual(weights[2], weights[5])
        self.assertGreater(weights[9], weights[5])
        with self.assertRaises(ValueError):
            rank_weights({2: float("nan")})

    def test_commit_block_is_kept_when_old_store_is_opened(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            db = sqlite3.connect(path)
            db.executescript("CREATE TABLE commits (epoch INTEGER, miner TEXT, digest TEXT, PRIMARY KEY(epoch, miner));"
                             "INSERT INTO commits VALUES (1, 'legacy', '" + "a" * 64 + "');")
            db.close()
            store = CommitmentStore(path)
            try:
                submission = Submission(1, "new", (500_000, 500_000) + (0,) * 29, ())
                salt = bytes(32)
                store.commit(1, "new", submission.commitment(salt), 10, 8, 11)
                self.assertEqual(store.commit_block(1, "new"), 10)
                self.assertIsNone(store.commit_block(1, "legacy"))
                store.reveal(submission, salt, 12, 12, 14)
                self.assertEqual(store.revealed(1)[0][0], "new")
            finally:
                store.close()

    def test_reference_strategies_submit_distinct_valid_allocations(self):
        swaps = [{"sqrt_price_x96": str(1 << 96), "amount0": "1000000"}]
        modes = ("baseline", "tight", "tail_hedged")
        allocations = [choose_submission(1, mode, swaps, 6, 6, "USDCUSDT0", mode=mode).band_ppm for mode in modes]
        self.assertTrue(all(valid_ladder(allocation) for allocation in allocations))
        self.assertEqual(len(set(allocations)), 3)
        self.assertEqual(copied_miners(list(zip(modes, range(3), allocations))), set())
        with self.assertRaises(ValueError):
            choose_submission(1, "other", swaps, 6, 6, "USDCUSDT0", mode="other")
