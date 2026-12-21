"""Orbital's x402 v2 scheme for finalized native test TAO transfers."""

import base64
from contextlib import closing
from hashlib import sha256
import json
import re
import secrets
import sqlite3

from market import rpc

CHAIN_ID = 945
NETWORK = "eip155:945"
SCHEME = "orbital-tao-transfer"
ASSET = "0x0000000000000000000000000000000000000000"
AMOUNT = 10**15  # 0.001 test TAO in the EVM's 18-decimal denomination.
QUOTE_SECONDS = 300
REDEEM_SECONDS = 86_400


class PaymentError(ValueError):
    def __init__(self, detail, status=402):
        super().__init__(detail)
        self.status = status


def encode(obj):
    return base64.b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode("ascii")


class TestnetPayments:
    def __init__(self, path, recipient, endpoint):
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", recipient) or recipient.lower() == ASSET:
            raise ValueError("ORBITAL_X402_RECIPIENT must be a nonzero Bittensor EVM address")
        self.path = path
        self.recipient = recipient
        self.endpoint = endpoint
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                "CREATE TABLE IF NOT EXISTS quotes ("
                "id TEXT PRIMARY KEY, issued INTEGER NOT NULL, valid_until INTEGER NOT NULL, "
                "resource TEXT NOT NULL, requirement TEXT NOT NULL, forecast TEXT NOT NULL, "
                "transaction_hash TEXT UNIQUE, payer TEXT)"
            )

    def quote(self, url, forecast, now):
        remaining = min(QUOTE_SECONDS, forecast["resolves_at"] - now)
        if remaining < 60:
            raise PaymentError("Forecast closes too soon to complete payment", 503)
        if int(rpc(self.endpoint, "eth_chainId", []), 16) != CHAIN_ID:
            raise RuntimeError("payment RPC is not Bittensor Testnet")
        secret = secrets.token_hex(32)
        quote_id = sha256(bytes.fromhex(secret)).hexdigest()
        required = {
            "scheme": SCHEME, "network": NETWORK, "amount": str(AMOUNT), "asset": ASSET,
            "payTo": self.recipient, "maxTimeoutSeconds": remaining,
            "extra": {"paymentFlow": "upfront", "assetSymbol": "TAO", "assetDecimals": 18,
                      "quote": secret, "transactionData": "0x" + quote_id, "expiresAt": now + remaining},
        }
        resource = {"url": url, "description": "Orbital seven-day stablecoin forecast",
                    "mimeType": "application/json"}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM quotes WHERE valid_until < ?", (now - REDEEM_SECONDS,))
            # Persist only the digest. The bearer secret stays in the client's
            # payment request and does not appear in public transaction data.
            saved = dict(required, extra={k: v for k, v in required["extra"].items() if k != "quote"})
            db.execute(
                "INSERT INTO quotes (id, issued, valid_until, resource, requirement, forecast) VALUES (?, ?, ?, ?, ?, ?)",
                (quote_id, now, now + remaining, json.dumps(resource), json.dumps(saved), json.dumps(forecast)),
            )
        return {"x402Version": 2, "error": "Native test TAO payment required",
                "resource": resource, "accepts": [required]}

    def redeem(self, header, now):
        try:
            if len(header) > 4096:
                raise ValueError
            envelope = json.loads(base64.b64decode(header, validate=True))
            accepted = envelope["accepted"]
            secret = accepted["extra"]["quote"]
            tx_hash = envelope["payload"]["transactionHash"]
            if (envelope["x402Version"] != 2 or not re.fullmatch(r"[0-9a-f]{64}", secret)
                    or not re.fullmatch(r"0x[0-9a-fA-F]{64}", tx_hash)):
                raise ValueError
        except (KeyError, TypeError, ValueError) as exc:
            raise PaymentError("Invalid x402 payment proof", 400) from exc
        quote_id = sha256(bytes.fromhex(secret)).hexdigest()
        tx_hash = tx_hash.lower()
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT issued, valid_until, resource, requirement, forecast, transaction_hash, payer FROM quotes WHERE id = ?",
                (quote_id,),
            ).fetchone()
            if row is None or now > row[1] + REDEEM_SECONDS:
                raise PaymentError("Payment quote has expired")
            issued, valid_until, resource, requirement, forecast, saved_hash, payer = row
            expected = json.loads(requirement)
            expected["extra"]["quote"] = secret
            if accepted != expected or envelope.get("resource") != json.loads(resource):
                raise PaymentError("Payment details do not match the quote", 400)
            if saved_hash and saved_hash != tx_hash:
                raise PaymentError("This quote has already been paid")
            if saved_hash is None:
                payer = self.verify(tx_hash, expected, issued, valid_until)
                with db:
                    db.execute(
                        "UPDATE quotes SET transaction_hash = ?, payer = ? WHERE id = ? AND transaction_hash IS NULL",
                        (tx_hash, payer, quote_id),
                    )
                    confirmed = db.execute("SELECT transaction_hash FROM quotes WHERE id = ?", (quote_id,)).fetchone()
                    if confirmed != (tx_hash,):
                        raise PaymentError("This quote has already been paid")
        return json.loads(forecast), {"success": True, "network": NETWORK, "transaction": tx_hash, "payer": payer}

    def verify(self, tx_hash, requirement, issued, valid_until):
        if int(rpc(self.endpoint, "eth_chainId", []), 16) != CHAIN_ID:
            raise RuntimeError("payment RPC is not Bittensor Testnet")
        tx = rpc(self.endpoint, "eth_getTransactionByHash", [tx_hash])
        receipt = rpc(self.endpoint, "eth_getTransactionReceipt", [tx_hash])
        if not tx or not receipt:
            raise PaymentError("Payment transfer is pending", 425)
        if (receipt.get("status") != "0x1" or receipt["transactionHash"].lower() != tx_hash
                or tx["hash"].lower() != tx_hash or tx["blockHash"] != receipt["blockHash"]
                or (tx.get("to") or "").lower() != requirement["payTo"].lower()
                or tx["from"].lower() == requirement["payTo"].lower()
                or int(tx["value"], 16) != int(requirement["amount"])
                or tx["input"].lower() != requirement["extra"]["transactionData"]):
            raise PaymentError("Transfer does not satisfy the payment quote")
        finalized = rpc(self.endpoint, "eth_getBlockByNumber", ["finalized", False])
        if not finalized:
            raise RuntimeError("Bittensor EVM finalized head is unavailable")
        if int(receipt["blockNumber"], 16) > int(finalized["number"], 16):
            raise PaymentError("Waiting for Bittensor finality", 425)
        block = rpc(self.endpoint, "eth_getBlockByNumber", [receipt["blockNumber"], False])
        if not block or block["hash"] != receipt["blockHash"]:
            raise PaymentError("Transfer is not in the finalized chain", 425)
        # Block timestamps may trail the server clock by one block.
        if not issued - 12 <= int(block["timestamp"], 16) <= valid_until:
            raise PaymentError("Transfer was included outside the quote window")
        return tx["from"]
