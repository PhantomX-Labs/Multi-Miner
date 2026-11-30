#!/usr/bin/env python3
"""
PhantomX Router / NAS Gateway
-----------------------------
A tiny standard-library HTTP gateway for an always-on router, NAS, mini PC or
Raspberry Pi. It does three things:

  1. Serves ../browser/index.html (the cloud-mining style dashboard).
  2. Proxies /api/poi/* to POOL_DOMAIN so the browser has no CORS problem.
  3. Runs the same Python PoI worker as ../terminal/poi_miner.py in a thread,
     so mining continues even when no browser is open.

IMPORTANT: this is a local worker dashboard, not a hosted cloud-mining service.
It reports local work only and does not create verifier-attested PoI evidence.

All user settings are in the CONFIGURATION block below.
"""

import contextlib
import hashlib
import io
import json
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ===========================================================================
# CONFIGURATION - edit these values before running on the router/NAS
# ===========================================================================

GATEWAY_PORT = 8080
# Bind to 0.0.0.0 so other devices on the LAN can open the dashboard.
GATEWAY_BIND = "0.0.0.0"

POOL_DOMAIN = "127.0.0.1:3000"
POOL_TLS_VERIFY = True

WORKER_NAME = "router-miner-01"
PAYMENT_ADDRESS = "phx1REPLACE_WITH_YOUR_BECH32M_ADDRESS"
DECLARED_CAPACITY = "router-worker"
OPERATOR_ID = "phantomx-miner"
WORKER_ROLE = "poi_worker"
CAPACITY_BYTES = "1 MiB"
DECLARED_MBPS = 100

POOL_EPOCH_SECONDS = 600
REQUIRE_TIME_SYNC = True
PROBE_INTERVAL_MS = 10000
SUBMIT_INTERVAL_MS = 60000
STATUS_INTERVAL_MS = 60000
HTTP_TIMEOUT_MS = 10000
BANDWIDTH_TEST_PATH = "/api/poi/bandwidth"
BANDWIDTH_TEST_BYTES = 2048
BANDWIDTH_TEST_INTERVAL_MS = 60000
BANDWIDTH_LIMIT_KBPS = 0

# Pool-observed speed test used by the dashboard's PoI Power field. It runs a
# real LibreSpeed-compatible challenge chain and only submits bytes counted by
# the pool. Disable it if your pool does not expose /api/speedtest/*.
POOL_SPEEDTEST_ENABLED = True
# Core expires a verified sample after 180 s; keep a margin below that TTL so
# the Qt wallet and the pool dashboard never fall back to "not_available".
POOL_SPEEDTEST_INTERVAL_MS = 150000
POOL_SPEEDTEST_PHASE_MS = 1200  # same fixed observation window used by the Qt wallet
POOL_SPEEDTEST_DOWNLOAD_REQUESTS = 2
POOL_SPEEDTEST_UPLOAD_CHUNKS = 64
POOL_SPEEDTEST_UPLOAD_CHUNK_BYTES = 1024 * 1024
POOL_SPEEDTEST_PING_SAMPLES = 5
POOL_SPEEDTEST_TIMEOUT_MS = 120000

# Mirror only pool-derived honesty fields. The pool applies the 180 s sample TTL;
# the gateway never computes or estimates these values locally.
POOL_STATUS_CACHE_MS = 2000

# Start mining automatically when the gateway starts.
AUTO_START = True

# ===========================================================================
# END OF CONFIGURATION
# ===========================================================================

TERMINAL_DIR = Path(__file__).resolve().parent.parent / "terminal"
BROWSER_INDEX = Path(__file__).resolve().parent.parent / "browser" / "index.html"
sys.path.insert(0, str(TERMINAL_DIR))
import poi_miner as miner  # noqa: E402

logs = deque(maxlen=200)
log_lock = threading.Lock()
miner_lock = threading.Lock()
stop_event = threading.Event()
worker_thread = None
running = False
last_pool_speedtest_ms = 0.0
pool_speedtest_result = {"status": "not_available"}
pool_status_cache = {"at": 0.0, "data": {}}


def log_line(text):
    stamp = time.strftime("%H:%M:%S")
    with log_lock:
        logs.append("[{}] {}".format(stamp, text))


@contextlib.contextmanager
def capture_miner_output():
    """Capture print() calls from the worker and forward them to the dashboard."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        yield buffer
    for line in buffer.getvalue().splitlines():
        if line:
            log_line(line)


def pool_url(path):
    scheme = "https" if miner.pool_tls else "http"
    host = "[{}]".format(miner.pool_host) if ":" in miner.pool_host else miner.pool_host
    return "{}://{}:{}{}".format(scheme, host, miner.pool_port, path)


def pool_http(method, path, body=None, content_type=None, timeout_ms=None):
    """One raw HTTP call to the pool. Bytes are never JSON-re-encoded here."""
    data = None
    headers = {"Accept": "application/json", "Connection": "close"}
    if body is not None:
        data = body if isinstance(body, (bytes, bytearray)) else str(body).encode("utf-8")
        headers["Content-Type"] = content_type or "application/json"
    request = urllib.request.Request(pool_url(path), data=data, headers=headers,
                                     method=method)
    context = None
    if miner.pool_tls and not POOL_TLS_VERIFY:
        context = ssl._create_unverified_context()
    timeout = (timeout_ms or HTTP_TIMEOUT_MS) / 1000.0
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            return response.getcode(), response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def pool_json(method, path, payload=None, timeout_ms=None):
    """JSON request/response helper for the pool-observed speed test."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
    code, data = pool_http(method, path, body, "application/json", timeout_ms)
    try:
        value = json.loads(data.decode("utf-8")) if data else {}
    except (ValueError, UnicodeDecodeError):
        value = {}
    return code, value


def pool_status_fields():
    """Return only pool/Core-authoritative values for the dashboard.

    PoI Power and Current Effort are mirrored from /api/status. The pool applies
    the verified-sample TTL and derives effort from finalized pool blocks; this
    gateway never substitutes a local estimate or an unfinalized candidate.
    """
    now = miner.now_ms()
    cached = pool_status_cache.get("data") or {}
    if cached and now - float(pool_status_cache.get("at") or 0) < POOL_STATUS_CACHE_MS:
        return dict(cached)

    unavailable = {
        "poi_power_display": "not_available",
        "poi_measurement_status": "not_available",
        "poi_measurement_ts": None,
        "poi_measurement_reason": "Pool status is not available",
        "current_effort": {"status": "not_available", "reason": "Pool status is not available"},
    }
    try:
        code, data = pool_json("GET", "/api/status")
    except Exception as error:
        unavailable["poi_measurement_reason"] = str(error)
        unavailable["current_effort"]["reason"] = str(error)
        return unavailable
    if code != 200 or not isinstance(data, dict):
        return unavailable

    effort = data.get("effort")
    if not isinstance(effort, dict):
        effort = {"status": "not_available", "reason": "No finalized pool block effort available"}
    fields = {
        "poi_power_display": data.get("poi_power_display") or "not_available",
        "poi_measurement_status": data.get("poi_measurement_status") or "not_available",
        "poi_measurement_ts": data.get("poi_measurement_ts"),
        "poi_measurement_reason": data.get("poi_measurement_reason") or "",
        "current_effort": dict(effort),
    }
    pool_status_cache["at"] = now
    pool_status_cache["data"] = fields
    return dict(fields)


def run_pool_speedtest(force=False):
    """Run the pool's real /api/speedtest/* challenge chain.

    The pool counts the bytes and the intervals themselves. This client only
    proves that it received the random download chunks; it never supplies Mbps.
    A fresh accepted PoI submit is required because /api/speedtest/finish binds
    the measurement to an evidence hash from real work.
    """
    global last_pool_speedtest_ms, pool_speedtest_result

    if not POOL_SPEEDTEST_ENABLED:
        pool_speedtest_result = {"status": "disabled"}
        return pool_speedtest_result
    if not miner.registered or not miner.worker_id:
        pool_speedtest_result = {"status": "skipped", "reason": "worker is not registered"}
        log_line("[speed] skipped: worker is not registered")
        return pool_speedtest_result
    if not miner.last_submit_evidence:
        pool_speedtest_result = {"status": "skipped", "reason": "no accepted submit evidence yet"}
        log_line("[speed] skipped: no accepted submit evidence yet")
        return pool_speedtest_result

    last_pool_speedtest_ms = miner.now_ms()
    try:
        code, config = pool_json("GET", "/api/speedtest/config")
        if code >= 400:
            raise RuntimeError("config HTTP {}: {}".format(code, config.get("error", "")))
        code, session = pool_json("POST", "/api/speedtest/session", {
            "protocol_version": miner.PROTOCOL_VERSION,
            "worker_id": miner.worker_id,
        })
        if code >= 300 or not session.get("ok") or not session.get("session_id"):
            raise RuntimeError("session HTTP {}: {}".format(code, session.get("error", "no session_id")))

        sid = session["session_id"]
        quoted = urllib.parse.quote(sid, safe="")
        chunks = max(4, min(16, int(session.get("max_chunks") or 16)))
        phase_seconds = max(0.1, float(POOL_SPEEDTEST_PHASE_MS) / 1000.0)
        proof_hashes = []
        download_count = max(1, int(POOL_SPEEDTEST_DOWNLOAD_REQUESTS))
        download_started = time.monotonic()
        for index in range(download_count):
            # A fixed observation window keeps the pool-side interval above its
            # 50 ms minimum even on loopback, where every request would
            # otherwise finish in the same millisecond and be rejected.
            if index:
                target = download_started + index * phase_seconds / max(1, download_count - 1)
                time.sleep(max(0.0, target - time.monotonic()))
            code, payload = pool_http("GET", "/api/speedtest/garbage?session={}&ckSize={}".format(
                quoted, chunks), timeout_ms=POOL_SPEEDTEST_TIMEOUT_MS)
            if code >= 300:
                raise RuntimeError("download HTTP {}".format(code))
            proof_hashes.append(hashlib.sha256(payload).hexdigest())
        proof = hashlib.sha256("".join(proof_hashes).encode("utf-8")).hexdigest()

        # The pool counts discarded request bodies on its own socket. Spreading
        # 1 MiB posts over the same observation window avoids a sub-50 ms
        # loopback upload while keeping every byte pool-observed.
        upload = bytes((i % 251) for i in range(max(1, int(POOL_SPEEDTEST_UPLOAD_CHUNK_BYTES))))
        upload_count = max(1, int(POOL_SPEEDTEST_UPLOAD_CHUNKS))
        upload_started = time.monotonic()
        for index in range(upload_count):
            if index:
                target = upload_started + index * phase_seconds / max(1, upload_count - 1)
                time.sleep(max(0.0, target - time.monotonic()))
            code, _ = pool_http("POST", "/api/speedtest/empty?session={}".format(quoted),
                                upload, "application/octet-stream", POOL_SPEEDTEST_TIMEOUT_MS)
            if code >= 300:
                raise RuntimeError("upload HTTP {}".format(code))

        for _ in range(max(0, int(POOL_SPEEDTEST_PING_SAMPLES))):
            code, ping = pool_json("GET", "/api/speedtest/ping?session={}".format(quoted))
            if code >= 300 or not ping.get("ping_token"):
                break
            pool_json("POST", "/api/speedtest/ping?session={}".format(quoted), {
                "protocol_version": miner.PROTOCOL_VERSION,
                "ping_token": ping["ping_token"],
            })
            time.sleep(0.02)

        code, result = pool_json("POST", "/api/speedtest/finish", {
            "protocol_version": miner.PROTOCOL_VERSION,
            "session_id": sid,
            "worker_id": miner.worker_id,
            "download_proof": proof,
            "evidence_hash_hex": miner.last_submit_evidence,
        }, POOL_SPEEDTEST_TIMEOUT_MS)
        if code >= 300 or not result.get("ok"):
            raise RuntimeError("finish HTTP {}: {}".format(
                code, result.get("error", "verification failed")))

        pool_speedtest_result = {
            "status": result.get("attestation_status", "measured"),
            "measured_download_mbps": result.get("measured_download_mbps"),
            "measured_upload_mbps": result.get("measured_upload_mbps"),
            "measured_rtt_ms": result.get("measured_rtt_ms"),
            "attestation_reason": result.get("attestation_reason", ""),
            "session_id": sid,
        }
        log_line("[speed] pool-observed: down={} Mbps up={} Mbps attestation={}".format(
            result.get("measured_download_mbps"), result.get("measured_upload_mbps"),
            result.get("attestation_status")))
    except Exception as error:
        pool_speedtest_result = {"status": "failed", "reason": str(error)}
        log_line("[speed] pool-observed test failed: {}".format(error))
    return pool_speedtest_result


def configure_miner():
    global miner_valid
    miner.POOL_DOMAIN = POOL_DOMAIN
    miner.POOL_TLS_VERIFY = POOL_TLS_VERIFY
    miner.WORKER_NAME = WORKER_NAME
    miner.PAYMENT_ADDRESS = PAYMENT_ADDRESS
    miner.DECLARED_CAPACITY = DECLARED_CAPACITY
    miner.OPERATOR_ID = OPERATOR_ID
    miner.WORKER_ROLE = WORKER_ROLE
    miner.CAPACITY_BYTES = CAPACITY_BYTES
    miner.DECLARED_MBPS = DECLARED_MBPS
    miner.POOL_EPOCH_SECONDS = POOL_EPOCH_SECONDS
    miner.REQUIRE_TIME_SYNC = REQUIRE_TIME_SYNC
    miner.PROBE_INTERVAL_MS = PROBE_INTERVAL_MS
    miner.SUBMIT_INTERVAL_MS = SUBMIT_INTERVAL_MS
    miner.STATUS_INTERVAL_MS = STATUS_INTERVAL_MS
    miner.HTTP_TIMEOUT_MS = HTTP_TIMEOUT_MS
    miner.BANDWIDTH_TEST_PATH = BANDWIDTH_TEST_PATH
    miner.BANDWIDTH_TEST_BYTES = BANDWIDTH_TEST_BYTES
    miner.BANDWIDTH_TEST_INTERVAL_MS = BANDWIDTH_TEST_INTERVAL_MS
    miner.BANDWIDTH_LIMIT_KBPS = BANDWIDTH_LIMIT_KBPS

    (miner.pool_host, miner.pool_port, miner.pool_tls,
     miner.pool_domain, miner_valid) = miner.parse_pool_domain(POOL_DOMAIN)
    with capture_miner_output():
        miner.try_time_sync()
    log_line("gateway pool: {} ({})".format(
        miner.pool_domain, "HTTPS" if miner.pool_tls else "HTTP"))


def miner_loop():
    while not stop_event.is_set():
        with miner_lock, capture_miner_output():
            if not miner.registered:
                miner.last_register_ms = miner.now_ms()
                miner.register_worker()
                if not miner.registered:
                    stop_event.wait(5.0)
                    continue

            tick = miner.now_ms()
            if tick - miner.last_probe_ms >= PROBE_INTERVAL_MS:
                miner.probe_network()
            if (BANDWIDTH_TEST_PATH and
                    tick - miner.last_bandwidth_test_ms >= BANDWIDTH_TEST_INTERVAL_MS):
                miner.run_bandwidth_test()
            if tick - miner.last_submit_ms >= SUBMIT_INTERVAL_MS:
                miner.submit_work()
            if (POOL_SPEEDTEST_ENABLED and miner.last_submit_evidence and
                    (not last_pool_speedtest_ms or
                     tick - last_pool_speedtest_ms >= POOL_SPEEDTEST_INTERVAL_MS)):
                run_pool_speedtest()
            if tick - miner.last_status_ms >= STATUS_INTERVAL_MS:
                miner.refresh_status()
        stop_event.wait(0.5)


def start_miner():
    global running, worker_thread, stop_event
    if running:
        return
    stop_event = threading.Event()
    running = True
    worker_thread = threading.Thread(target=miner_loop, daemon=True)
    worker_thread.start()
    log_line("worker started")


def stop_miner(send_offline=True):
    global running
    if not running:
        return
    stop_event.set()
    if worker_thread:
        worker_thread.join(timeout=3.0)
    with miner_lock, capture_miner_output():
        if send_offline and miner.worker_id:
            miner.mark_offline()
    running = False
    log_line("worker stopped")


def status_snapshot():
    with miner_lock:
        avg_down = ((miner.download_kbps_sum // miner.download_samples)
                    if miner.download_samples else 0)
        avg_up = ((miner.upload_kbps_sum // miner.upload_samples)
                  if miner.upload_samples else 0)
        data = {
            "mode": "gateway",
            "running": running,
            "registered": miner.registered,
            "worker_id": miner.worker_id,
            "pending_units": miner.pending_units,
            "probe_count": miner.probe_count,
            "download_kbps": (miner.measured_download_kbps
                              if miner.measured_download_ok else avg_down),
            "upload_kbps": (miner.measured_upload_kbps
                            if miner.measured_upload_ok else avg_up),
            "epoch": miner.current_epoch(),
            "pool_domain": miner.pool_domain,
            "pool_speedtest": dict(pool_speedtest_result),
            "logs": list(logs),
        }
    data.update(pool_status_fields())
    return data


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, content_type="application/json"):
        if not isinstance(body, bytes):
            body = str(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, separators=(",", ":")))

    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                self._send(200, BROWSER_INDEX.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                self._send(404, "browser/index.html is missing", "text/plain")
        elif path == "/api/gateway/status":
            self._json(200, status_snapshot())
        elif path.startswith("/api/poi/") or path.startswith("/api/speedtest/"):
            self._proxy()
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/api/gateway/"):
            self._gateway_action(path[len("/api/gateway/"):])
        elif path.startswith("/api/poi/") or path.startswith("/api/speedtest/"):
            self._proxy()
        else:
            self._send(404, "not found", "text/plain")

    def _gateway_action(self, name):
        if name == "start":
            start_miner()
            message = "worker started"
        elif name == "stop":
            stop_miner()
            message = "worker stopped"
        elif name in ("probe", "speedtest", "estimate"):
            with miner_lock, capture_miner_output():
                if not miner.registered:
                    log_line("register first")
                    message = "worker is not registered"
                elif name == "probe":
                    miner.probe_network()
                    message = "probe complete"
                elif name == "estimate":
                    miner.run_bandwidth_test()
                    message = "informational estimate complete"
                else:
                    result = run_pool_speedtest(force=True)
                    message = "pool-observed test " + str(result.get("status"))
                    if result.get("reason"):
                        message += ": " + str(result["reason"])
        else:
            self._json(404, {"ok": False, "message": "unknown action"})
            return
        self._json(200, {"ok": True, "message": message})

    def _proxy(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(length) if length else None
        scheme = "https" if miner.pool_tls else "http"
        host = "[{}]".format(miner.pool_host) if ":" in miner.pool_host else miner.pool_host
        url = "{}://{}:{}{}".format(scheme, host, miner.pool_port, self.path)
        headers = {"Accept": "application/json"}
        if body:
            headers["Content-Type"] = (self.headers.get("Content-Type")
                                       or "application/json")
        request = urllib.request.Request(url, data=body, headers=headers,
                                         method=self.command)
        context = None
        if scheme == "https" and not POOL_TLS_VERIFY:
            context = ssl._create_unverified_context()
        content_type = "application/json"
        try:
            with urllib.request.urlopen(request, timeout=POOL_SPEEDTEST_TIMEOUT_MS / 1000.0,
                                        context=context) as response:
                code, data = response.getcode(), response.read()
                content_type = response.headers.get("Content-Type") or content_type
        except urllib.error.HTTPError as error:
            code, data = error.code, error.read()
        except Exception as error:
            code, data = 0, json.dumps({"error": str(error)}).encode("utf-8")
        self._send(code, data, content_type)


def create_server(port=None, bind=None):
    return ThreadingHTTPServer((bind or GATEWAY_BIND, port or GATEWAY_PORT),
                               GatewayHandler)


def main():
    global miner_valid
    configure_miner()
    if not miner_valid:
        print("[fatal] POOL_DOMAIN is empty or invalid")
        return 1
    if AUTO_START:
        start_miner()
    server = create_server()
    print("[gateway] dashboard: http://<this-host>:{}/".format(GATEWAY_PORT))
    print("[gateway] proxy: /api/poi/* -> {}".format(miner.pool_domain))
    print("[gateway] press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        stop_miner()
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
