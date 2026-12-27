import unittest
from unittest.mock import patch
import tempfile
from fractions import Fraction
from pathlib import Path

from commitments import CommitmentStore
from epochs import EpochSchedule
from market import collect_history, decode_swap
from nonce_store import SQLiteNonceStore
from outcomes import FORECAST_SECONDS, MarketEpochStore, forecast_window
from orbital_market import SWAP_TOPIC, decode_orbital_swap, load_deployment
from protocol import Forecast, Submission, verify_reveal
from replay_builder import build_replay
from scoring import brier_skill, combined_reward, forecast_edge, ladder_net_value
from strategy import DEPEG_BPS, REFERENCE_LADDER_PPM, choose_submission, peg_quality_bps
from weights import eligible_weights


class ProtocolTest(unittest.TestCase):
    def test_market_history_pins_a_single_finalized_boundary(self):
        clocked = {"number": hex(2001), "hash": "0x" + "a" * 64}
        with patch("market.rpc", side_effect=["0xa4b1", clocked, clocked, [], [], clocked]) as read:
            self.assertEqual(collect_history("unused", 2001, 2001), [])
        log_ranges = [call.args[2][0] for call in read.call_args_list if call.args[1] == "eth_getLogs"]
        self.assertEqual([(r["fromBlock"], r["toBlock"]) for r in log_ranges], [("0x1", hex(2000)), (hex(2001), hex(2001))])
        with patch("market.rpc", side_effect=["0xa4b1", clocked, clocked, [], [], dict(clocked, hash="changed")]):
            with self.assertRaisesRegex(ValueError, "market block changed"):
                collect_history("unused", 2001, 2001)

    def test_forecast_window_uses_starting_swap_and_finalized_boundary(self):
        origin_hash = "0x" + "a" * 64
        end_hash = "0x" + "b" * 64
        start_time = 100
        initial_price = 1 << 96
        blocks = {
            "0x1": {"number": "0x1", "hash": origin_hash, "timestamp": hex(start_time)},
            "0x2": {"number": "0x2", "hash": end_hash, "timestamp": hex(start_time + FORECAST_SECONDS)},
            "finalized": {"number": "0x3", "timestamp": hex(start_time + FORECAST_SECONDS + 1)},
        }
        with patch("outcomes.rpc", side_effect=lambda _, method, args: blocks[args[0]]
                   if method == "eth_getBlockByNumber" else [] if method == "eth_getLogs" else self.fail(method)):
            result = forecast_window("unused", 1, origin_hash, initial_price)
        self.assertEqual((result["end_block"], result["end_hash"], result["prices"]), (2, end_hash, [initial_price]))

    def test_rewards_require_both_verified_edges(self):
        self.assertEqual(combined_reward(Fraction(1, 2), Fraction(0)), Fraction(27, 20))
        self.assertEqual(combined_reward(Fraction(0), Fraction(1, 2)), Fraction(23, 20))
        with self.assertRaises(ValueError):
            combined_reward(None, Fraction(0))
        self.assertEqual(combined_reward(Fraction(2), Fraction(0)), Fraction(17, 10))

    def test_replay_uses_pinned_real_swap_inputs(self):
        swaps = [
            {"transaction_hash": "0x" + format(i, "064x"), "block": 101 + i,
             "log_index": 0, "amount0": str(1_000_000 * (i + 1)),
             "amount1": str(-999_000 * (i + 1))}
            for i in range(6)
        ]
        end_hash = "0x" + "a" * 64
        replay = build_replay(swaps, 100, 110, end_hash, sample=2, largest=1)
        self.assertEqual(replay["toBlockHash"], end_hash)
        self.assertEqual(replay["population"], 6)
        self.assertIn(swaps[-1]["transaction_hash"], replay["tx"])
        self.assertEqual(len(replay["tx"]), len(replay["amountIn"]))
        self.assertEqual(replay, build_replay(swaps, 100, 110, end_hash, sample=2, largest=1))
        with self.assertRaises(ValueError):
            build_replay(swaps + swaps[:1], 100, 110, end_hash)

    def test_commit_reveal_binds_epoch_and_salt(self):
        salt = bytes(range(32))
        forecast = Forecast("USDC", 100, 10_000)
        bands = (1_000_000,) + (0,) * 30
        submission = Submission(4, "5miner", bands, (forecast,))
        digest = submission.commitment(salt)
        self.assertTrue(verify_reveal(submission, salt, digest))
        self.assertFalse(verify_reveal(Submission(5, "5miner", bands, (forecast,)), salt, digest))
        self.assertFalse(verify_reveal(submission, b"x" * 32, digest))
        with self.assertRaises(ValueError):
            submission.commitment(b"short")

    def test_rejects_invalid_allocation(self):
        with self.assertRaises(ValueError):
            Submission(1, "5miner", (0,) * 31, ())

    def test_forecasts_score_against_baseline(self):
        baseline = (500_000, 500_000)
        self.assertEqual(brier_skill(baseline, (0, 1), baseline), 0)
        self.assertEqual(brier_skill((0, 1_000_000), (0, 1), baseline), 1)
        self.assertLess(brier_skill((1_000_000, 0), (0, 1), baseline), 0)

    def test_tiny_trades_cannot_outvote_large_trade(self):
        baseline = (500_000, 500_000)
        forecast = (0, 0)
        outcomes = (0, 1)
        self.assertGreater(brier_skill(forecast, outcomes, baseline, (1_000, 1)), 0)
        self.assertLess(brier_skill(forecast, outcomes, baseline, (1, 1_000)), 0)
        with self.assertRaises(ValueError):
            brier_skill(forecast, outcomes, baseline, (1, 0))

    def test_improved_forecast_reward_is_accepted_for_weights(self):
        self.assertEqual(eligible_weights({4: 1.5}), {4: 1.5})

    def test_commitments_survive_restart_and_enforce_block_windows(self):
        submission = Submission(2, "5miner", (1_000_000,) + (0,) * 30, ())
        salt = bytes(range(32))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "commitments.sqlite3"
            store = CommitmentStore(path)
            store.commit(2, "5miner", submission.commitment(salt), 11, 10, 12)
            with self.assertRaises(ValueError):
                store.commit(2, "5miner", submission.commitment(salt), 11, 10, 12)
            store.close()
            store = CommitmentStore(path)
            self.assertTrue(store.verify(submission, salt, 15, 13, 16))
            self.assertFalse(store.verify(submission, b"z" * 32, 15, 13, 16))
            with self.assertRaises(ValueError):
                store.verify(submission, salt, 12, 13, 16)
            store.close()

    def test_decode_signed_swap_amounts(self):
        word = lambda value: format(value % (1 << 256), "064x")
        event = {"data": "0x" + word(1250000) + word(-1249000) + word(1 << 96) + word(1_000_000) + word(0), "blockNumber": "0x10", "blockHash": "0xblock", "transactionHash": "0xtx", "logIndex": "0x2"}
        result = decode_swap(event)
        self.assertEqual((result["amount0"], result["amount1"], result["block"], result["log_index"]), ("1250000", "-1249000", 16, 2))
        with self.assertRaises(ValueError):
            decode_swap({"data": "0x"})

    def test_weights_reject_invalid_or_empty_scores(self):
        self.assertEqual(eligible_weights({4: 0, 2: 0.5}), {2: 0.5})
        for scores in ({1: float("nan")}, {1: -1}, {1: 0}, {True: 1}):
            with self.assertRaises(ValueError):
                eligible_weights(scores)

    def test_ladder_net_value_accounts_for_costs(self):
        self.assertEqual(ladder_net_value(1000, 100, 200, 50, 25), 625)
        with self.assertRaises(ValueError):
            ladder_net_value(1000, -1, 0, 0, 0)

    def test_epoch_windows_and_future_observation(self):
        schedule = EpochSchedule(360, 60, 60)
        self.assertEqual(schedule.at(359)["phase"], "reveal")
        self.assertEqual(schedule.at(360)["phase"], "commit")
        self.assertEqual(schedule.at(419)["phase"], "commit")
        self.assertEqual(schedule.at(420)["phase"], "observe")
        self.assertEqual(schedule.at(480)["phase"], "observe")
        self.assertEqual(schedule.at(659)["observe_end"], 659)
        self.assertEqual(schedule.at(660)["phase"], "reveal")
        with self.assertRaises(ValueError):
            EpochSchedule(120, 60, 60)

    def test_nonce_replay_rejected_across_restart(self):
        import time
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "auth.sqlite3"
            nonce = time.time_ns()
            store = SQLiteNonceStore(path)
            self.assertTrue(store.check_and_store("5miner", nonce))
            self.assertFalse(store.check_and_store("5miner", nonce))
            store.close()
            store = SQLiteNonceStore(path)
            self.assertFalse(store.check_and_store("5miner", nonce))
            self.assertTrue(store.check_and_store("5other", nonce))
            store.close()

    def test_reveal_is_recorded_once(self):
        submission = Submission(2, "5miner", (1_000_000,) + (0,) * 30, ())
        salt = bytes(range(32))
        with tempfile.TemporaryDirectory() as directory:
            store = CommitmentStore(Path(directory) / "store.sqlite3")
            store.commit(2, "5miner", submission.commitment(salt), 721, 720, 779)
            store.reveal(submission, salt, 780, 780, 839)
            self.assertEqual(store.revealed(2)[0][0], "5miner")
            with self.assertRaises(ValueError):
                store.reveal(submission, salt, 781, 780, 839)
            store.close()

    def test_baseline_miner_uses_exact_band_menu_and_price(self):
        self.assertEqual(len(DEPEG_BPS), 31)
        self.assertEqual(peg_quality_bps(1 << 96, 6, 6), 10_000)
        swaps = [{"sqrt_price_x96": str(1 << 96), "amount0": "1000000"}]
        proposal = choose_submission(1, "5miner", swaps, 6, 6, "USDCUSDT0")
        self.assertEqual(sum(proposal.band_ppm), 1_000_000)
        self.assertEqual(len(proposal.forecasts), 30)
        self.assertEqual(proposal.band_ppm, REFERENCE_LADDER_PPM)
        self.assertEqual(proposal.band_ppm[-1], 30_000)

    def test_forecast_edge_requires_complete_future_resolution(self):
        current = [{"sqrt_price_x96": str(1 << 96), "amount0": "1000000"}]
        proposal = choose_submission(1, "5miner", current, 6, 6, "USDCUSDT0")
        baseline = {("USDCUSDT0", f.threshold_bps): 500_000 for f in proposal.forecasts}
        skill = forecast_edge(proposal, current, baseline, "USDCUSDT0", 6, 6)
        self.assertGreater(skill, 0)
        independent_ladder = Submission(proposal.epoch, proposal.miner_hotkey,
                                        (500_000,) + (0,) * 29 + (500_000,), proposal.forecasts)
        self.assertEqual(forecast_edge(independent_ladder, current, baseline, "USDCUSDT0", 6, 6), skill)
        with self.assertRaises(ValueError):
            forecast_edge(proposal, [], baseline, "USDCUSDT0", 6, 6)

    def test_market_snapshots_are_immutable_and_persistent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market.sqlite3"
            store = MarketEpochStore(path)
            a, b = "0x" + "a" * 64, "0x" + "b" * 64
            store.start(3, 100, a)
            store.start(3, 100, a)
            with self.assertRaises(ValueError):
                store.start(3, 101, a)
            store.end(3, 200, b)
            with self.assertRaises(ValueError):
                store.end(3, 201, b)
            store.close()
            store = MarketEpochStore(path)
            self.assertEqual(store.get(3)["end_block"], 200)
            store.finish(3, {"reward": "verified"}, b)
            with self.assertRaises(ValueError):
                store.finish(3, {"reward": "changed"}, b)
            store.close()

    def test_deployment_indices_match_sorted_addresses(self):
        registry = Path(__file__).resolve().parents[1] / "deployments.json"
        for chain_id in (421614, 46630, 11155111, 84532):
            deployment = load_deployment(registry, chain_id)
            self.assertEqual(len(deployment["assets"]), 4)
            self.assertEqual([a["address"] for a in deployment["assets"]], sorted(a["address"] for a in deployment["assets"]))

    def test_decode_orbital_swap_uses_index_specific_decimals(self):
        assets = ({"symbol": "USDC", "decimals": 6}, {"symbol": "DAI", "decimals": 18})
        event = {
            "topics": [SWAP_TOPIC, "0x" + "0" * 24 + "a" * 40],
            "data": "0x" + "".join(format(n, "064x") for n in (0, 1, 1_000_000, 999_000_000_000_000_000)),
            "blockNumber": "0x10", "blockHash": "0x" + "a" * 64,
            "transactionHash": "0x" + "b" * 64, "logIndex": "0x2",
        }
        swap = decode_orbital_swap(event, assets)
        self.assertEqual((swap["asset_in"], swap["asset_out"], swap["amount_in_decimals"], swap["amount_out_decimals"]), ("USDC", "DAI", 6, 18))
        event["data"] = "0x" + "".join(format(n, "064x") for n in (0, 2, 1_000_000, 1))
        with self.assertRaises(ValueError):
            decode_orbital_swap(event, assets)


if __name__ == "__main__":
    unittest.main()
