import base64
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from forecast_api import create_app
from outcomes import MarketEpochStore


class ForecastApiTest(unittest.TestCase):
    def test_public_api_starts_before_settlement_without_payments(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "validator.sqlite3"
            with patch.dict(os.environ, {"ORBITAL_STATE_PATH": str(path)}, clear=True):
                client = TestClient(create_app())
            self.assertEqual(client.get("/health").json(), {"status": "ok"})
            ladder = client.get("/v1/ladder")
            self.assertEqual(ladder.status_code, 503)
            self.assertEqual(ladder.json()["detail"], "No settled ladder available")
            forecast = client.get("/v1/forecast")
            self.assertEqual(forecast.status_code, 503)
            self.assertNotIn("PAYMENT-REQUIRED", forecast.headers)
            self.assertEqual(client.get("/v1/forecast/status").json()["status"], "payments_unavailable")
            self.assertEqual(list(Path(directory).iterdir()), [])

            store = MarketEpochStore(path)
            try:
                start_hash = "0x" + "1" * 64
                end_hash = "0x" + "2" * 64
                weight_hash = "0x" + "3" * 64
                store.start(1, 10, start_hash)
                store.end(1, 20, end_hash)
                self.assertEqual(client.get("/v1/ladder").status_code, 503)
                store.finish(1, {
                    "netuid": 744, "start_hash": start_hash, "end_hash": end_hash, "weight_status": "submitted",
                    "miners": {"hotkey": {"uid": 1, "reward": 1, "band_ppm": [500_000, 500_000] + [0] * 29,
                                          "ladder_skill_num": 1, "ladder_skill_den": 1}},
                }, weight_hash)
                self.assertEqual(client.get("/v1/ladder").status_code, 503)
                store.confirm_weights(1, 23, {1: 1.0})
                ladder = client.get("/v1/ladder")
                self.assertEqual(ladder.status_code, 200)
                self.assertEqual(ladder.json()["weight_block_hash"], weight_hash)
                self.assertEqual(ladder.json()["rankings"][0]["miner_hotkey"], "hotkey")
                self.assertEqual(ladder.json()["rankings"][0]["ladder_skill"], 1)
                self.assertNotIn("scores", ladder.json())
            finally:
                store.close()

    def test_payment_quote_uses_render_public_url(self):
        with TemporaryDirectory() as directory:
            with patch.dict(os.environ, {
                "ORBITAL_STATE_PATH": str(Path(directory) / "validator.sqlite3"),
                "ORBITAL_X402_RECIPIENT": "0x" + "1" * 40,
                "RENDER_EXTERNAL_URL": "https://orbital-example.onrender.com/",
            }, clear=True):
                client = TestClient(create_app())
            self.assertEqual(client.get("/v1/forecast").status_code, 503)
            with (
                patch("forecast_api.time.time", return_value=100),
                patch("forecast_api.current_forecast", return_value={"resolves_at": 1000}),
                patch("bittensor_payments.rpc", return_value="0x3b1"),
            ):
                self.assertEqual(client.get("/v1/forecast/status").json()["status"], "ready")
                response = client.get("/v1/forecast?demo=1")
            self.assertEqual(response.status_code, 402)
            offer = json.loads(base64.b64decode(response.headers["PAYMENT-REQUIRED"]))
            self.assertEqual(offer["resource"]["url"], "https://orbital-example.onrender.com/v1/forecast")
            self.assertEqual(offer["accepts"][0]["network"], "eip155:945")
