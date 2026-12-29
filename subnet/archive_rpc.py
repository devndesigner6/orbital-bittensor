"""Pace read-only Anvil archive traffic through one loopback endpoint."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Lock, Thread
import time
from urllib.error import HTTPError

from market import rpc

READ_METHODS = {
    "eth_blockNumber", "eth_call", "eth_chainId", "eth_feeHistory", "eth_gasPrice",
    "eth_getBalance", "eth_getBlockByHash",
    "eth_getBlockByNumber", "eth_getBlockReceipts", "eth_getCode", "eth_getLogs",
    "eth_getProof", "eth_getStorageAt", "eth_getTransactionByHash", "eth_getTransactionCount",
    "eth_getTransactionReceipt", "eth_maxPriorityFeePerGas", "net_version", "web3_clientVersion",
}
PINNED_STATE_METHODS = {"eth_getBalance", "eth_getCode", "eth_getStorageAt", "eth_getTransactionCount"}


@contextmanager
def paced_archive_rpc(upstream, *, pinned_block=None, block_hash=None, state_reads=None):
    lock = Lock()
    next_read = 0.0

    def read(request):
        nonlocal next_read
        result = {"jsonrpc": "2.0", "id": request.get("id")}
        method, params = request.get("method"), request.get("params", [])
        if not isinstance(method, str) or method not in READ_METHODS or not isinstance(params, list):
            return {**result, "error": {"code": -32601, "message": "Archive proxy accepts chain reads only"}}
        key = None
        if (state_reads is not None and block_hash and method in PINNED_STATE_METHODS
                and params and params[-1] == pinned_block):
            key = (upstream, block_hash, method, json.dumps(params, separators=(",", ":")))
        with lock:
            if key is not None and key in state_reads:
                return {**result, "result": state_reads[key]}
            time.sleep(max(0, next_read - time.monotonic()))
            try:
                result["result"] = rpc(upstream, method, params)
            except (OSError, ValueError, RuntimeError) as error:
                throttled = isinstance(error, HTTPError) and error.code == 429
                result["error"] = {"code": -32005 if throttled else -32000,
                                   "message": "Archive rate limit reached" if throttled else "Archive read unavailable"}
                next_read = time.monotonic() + (10 if throttled else 0.5)
                return result
            if key is not None and result["result"] is not None and len(state_reads) < 8192:
                state_reads[key] = result["result"]
            next_read = time.monotonic() + 0.5
            return result

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1_000_000:
                    raise ValueError("Invalid request length")
                request = json.loads(self.rfile.read(size))
                requests = request if isinstance(request, list) else [request]
                if not requests or not all(isinstance(item, dict) for item in requests):
                    raise ValueError("Invalid JSON-RPC request")
                responses = [read(item) for item in requests]
                data = json.dumps(responses if isinstance(request, list) else responses[0]).encode()
            except ValueError:
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()
