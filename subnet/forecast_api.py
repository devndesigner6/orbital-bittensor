"""Read validator evidence and serve testnet x402 forecasts."""

from contextlib import closing
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import sqlite3
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from bittensor_payments import TestnetPayments, PaymentError, encode
from outcomes import FORECAST_SECONDS
from strategy import FORECAST_BPS

PAID_PATH = "/v1/forecast"
PUBLISHED_LADDER = Path(__file__).with_name("settled-ladder.json")


def _connect(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def latest_ladder(db, before=None):
    if before is None:
        before = 1 << 62
    row = db.execute(
        "SELECT epoch, result_json, weight_block_hash FROM market_epochs "
        "WHERE epoch < ? AND weight_block_hash IS NOT NULL "
        "AND json_extract(result_json, '$.weight_status') = 'applied' ORDER BY epoch DESC LIMIT 1",
        (before,),
    ).fetchone()
    if not row:
        return None
    epoch, result, weight_block_hash = row
    evidence = json.loads(result)
    candidates = {hotkey: item for hotkey, item in evidence["miners"].items()
                  if item["reward"] > 0 and item.get("band_ppm") and "ladder_skill_num" in item}
    if not candidates:
        return None
    key, best = max(candidates.items(), key=lambda item: (
        Fraction(item[1]["ladder_skill_num"], item[1]["ladder_skill_den"]), item[0]
    ))
    rankings = sorted(
        ({"uid": item["uid"], "miner_hotkey": hotkey, "reward": item["reward"],
          "ladder_skill": float(Fraction(item["ladder_skill_num"], item["ladder_skill_den"])),
          "forecast_history_count": item.get("forecast_history_count", 0),
          "weight": evidence["applied_weights"].get(str(item["uid"]), 0)}
         for hotkey, item in evidence["miners"].items() if "ladder_skill_num" in item),
        key=lambda row: (-row["reward"], row["uid"]),
    )
    return {"epoch": epoch, "netuid": evidence.get("netuid"), "miner_hotkey": key, "band_ppm": best["band_ppm"],
            "weight_block_hash": weight_block_hash,
            "weight_verified_block": evidence.get("weight_verified_block"),
            "market_start_hash": evidence["start_hash"], "market_end_hash": evidence["end_hash"],
            "rankings": rankings,
            "scores": {hotkey: max(Fraction(0), 1 + Fraction(item["forecast_skill_num"], item["forecast_skill_den"]))
                       for hotkey, item in candidates.items() if item.get("forecast_history_count", 0) > 0}}


def current_forecast(path, now):
    with closing(_connect(path)) as db:
        snapshots = db.execute(
            "SELECT s.epoch, s.timestamp, m.start_hash FROM forecast_starts s "
            "JOIN market_epochs m ON m.epoch = s.epoch "
            "WHERE s.timestamp > ? AND s.timestamp <= ? ORDER BY s.epoch DESC",
            (now - FORECAST_SECONDS, now),
        )
        for epoch, timestamp, block_hash in snapshots:
            prior = latest_ladder(db, before=epoch)
            if prior is None:
                return None
            weighted = dict.fromkeys(FORECAST_BPS, Fraction(0))
            total = Fraction(0)
            miners = 0
            for hotkey, raw in db.execute("SELECT miner, submission FROM reveals WHERE epoch = ?", (epoch,)):
                weight = Fraction(str(prior["scores"].get(hotkey, 0)))
                if weight <= 0:
                    continue
                forecasts = [f for f in json.loads(raw)["forecasts"] if f["asset"] == "USDCUSDT0"]
                probabilities = {f["threshold_bps"]: f["probability_ppm"] for f in forecasts}
                if set(probabilities) != set(FORECAST_BPS):
                    continue
                for threshold, probability in probabilities.items():
                    weighted[threshold] += weight * probability
                total += weight
                miners += 1
            if total:
                return {"epoch": epoch, "market": "USDC/USDT0", "observed_from": timestamp,
                        "resolves_at": timestamp + FORECAST_SECONDS, "source_start_hash": block_hash,
                        "scoring_epoch": prior["epoch"], "weight_block_hash": prior["weight_block_hash"],
                        "miner_count": miners, "thresholds": [
                            {"threshold_bps": threshold, "probability_ppm": round(probability / total)}
                            for threshold, probability in weighted.items()
                        ]}
    return None


def public_ladder(path):
    try:
        with closing(_connect(path)) as db:
            result = latest_ladder(db)
    except sqlite3.OperationalError:
        result = None
    if result is not None:
        result.pop("scores")
        return result
    try:
        published = json.loads(PUBLISHED_LADDER.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if (not isinstance(published, dict) or published.get("netuid") != 744
            or type(published.get("weight_verified_block")) is not int or published["weight_verified_block"] <= 0
            or not re.fullmatch(r"0x[0-9a-fA-F]{64}", str(published.get("weight_block_hash")))):
        return None
    return published


def create_app():
    path = Path(os.getenv("ORBITAL_STATE_PATH", ".state/validator.sqlite3"))
    recipient = os.getenv("ORBITAL_X402_RECIPIENT")
    public_url = os.getenv("ORBITAL_PUBLIC_API_URL") or os.getenv("RENDER_EXTERNAL_URL")
    payments = None
    if recipient:
        payments = TestnetPayments(
            Path(os.getenv("ORBITAL_X402_STATE_PATH", str(path.with_suffix(".payments.sqlite3")))),
            recipient,
            os.getenv("ORBITAL_BT_EVM_RPC", "https://test.chain.opentensor.ai"),
        )
    app = FastAPI(title="Orbital", redirect_slashes=False, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/v1/ladder")
    def ladder():
        result = public_ladder(path)
        if result is None:
            raise HTTPException(503, "No settled ladder available", headers={"Cache-Control": "no-store"})
        return result

    @app.get("/v1/forecast/status")
    def forecast_status():
        status = "payments_unavailable"
        if payments is not None:
            try:
                status = "ready" if current_forecast(path, int(time.time())) else "awaiting_scored_forecast"
            except (sqlite3.OperationalError, OSError):
                status = "data_unavailable"
        return JSONResponse({"status": status}, headers={"Cache-Control": "no-store"})

    @app.get(PAID_PATH)
    def forecast(request: Request):
        headers = {"Cache-Control": "private, no-store"}
        if payments is None:
            raise HTTPException(503, "Forecast payments are unavailable", headers=headers)
        now = int(time.time())
        signature = request.headers.get("PAYMENT-SIGNATURE")
        try:
            if signature:
                body, receipt = payments.redeem(signature, now)
                headers["PAYMENT-RESPONSE"] = encode(receipt)
                return JSONResponse(body, headers=headers)
            body = current_forecast(path, now)
            if body is None:
                raise HTTPException(503, "No active forecast with settled miner scores", headers=headers)
            resource_url = public_url.rstrip("/") + PAID_PATH if public_url else str(request.url.replace(query=""))
            required = payments.quote(resource_url, body, now)
        except PaymentError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=exc.status, headers=headers)
        except (sqlite3.OperationalError, OSError, RuntimeError):
            raise HTTPException(503, "Market data or payment verification unavailable", headers=headers) from None
        headers["PAYMENT-REQUIRED"] = encode(required)
        return JSONResponse({"detail": required["error"]}, status_code=402, headers=headers)

    return app


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Export the latest applied ladder from a validator database")
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    with closing(_connect(args.database)) as db:
        result = latest_ladder(db)
    if result is None:
        parser.exit(1, "No applied ladder to publish.\n")
    result.pop("scores")
    print(json.dumps(result, indent=2, allow_nan=False))
