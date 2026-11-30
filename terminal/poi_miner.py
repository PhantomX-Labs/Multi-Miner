#!/usr/bin/env python3
"""
PhantomX Terminal PoI Worker
----------------------------
A dependency-free Python client that uses the same token-free PhantomX pool
protocol v2 worker API as the ESP32 Arduino sketch. It runs on Linux, macOS,
Raspberry Pi and Android Termux.

IMPORTANT: This client reports WORK, it does not create consensus-valid proof.
PhantomX PoI evidence must be measured and attested by independent verifiers.
Self-reported values are accounting hints only; see docs/POOL_API.md.

All user settings are in the CONFIGURATION block below.
"""

import hashlib
import json
import platform
import socket
import ssl
import struct
import sys
import time
import urllib.error
import urllib.request

# ===========================================================================
# CONFIGURATION - edit these values before running
# ===========================================================================

# ---- PhantomX pool (required) ---------------------------------------------
# The ONLY pool setting, e.g. "127.0.0.1:3000" or "https://pool.example.com".
# An optional scheme is accepted. Without a scheme, loopback uses HTTP on 3000
# and any other host uses HTTPS on 443, matching the Qt miner convention.
POOL_DOMAIN = "127.0.0.1:3000"
# True = verify certificates with the system CA bundle. False = accept any
# certificate (local/regtest/self-signed pool only).
POOL_TLS_VERIFY = True

# ---- Worker identity (required) -------------------------------------------
WORKER_NAME = "terminal-miner-01"
# Your bech32m PHX payout address. Double-check it before running.
PAYMENT_ADDRESS = "phx1REPLACE_WITH_YOUR_BECH32M_ADDRESS"
# Informational capacity tag sent at registration.
DECLARED_CAPACITY = "terminal-worker"
# Pool-side worker identity fields. The pool requires worker_id, operator_id
# and role on POST /api/poi/register. local_worker_id() builds the default
# worker_id as "pool_domain/address.worker_name".
OPERATOR_ID = "phantomx-miner"
WORKER_ROLE = "poi_worker"
CAPACITY_BYTES = "1 MiB"
DECLARED_MBPS = 100

# ---- Timing and PoI work ---------------------------------------------------
PROBE_INTERVAL_MS = 10000
SUBMIT_INTERVAL_MS = 60000
STATUS_INTERVAL_MS = 60000
HTTP_TIMEOUT_MS = 10000
# Pool accounting epoch length in seconds (10 minutes in the current design).
POOL_EPOCH_SECONDS = 600
# If true, shares are skipped until a plausible UTC clock is available.
REQUIRE_TIME_SYNC = True
NTP_SERVER = "time.google.com"
NTP_SERVER_2 = "time.cloudflare.com"
NTP_SERVER_3 = ""
# Maximum work units accumulated between two submissions.
MAX_UNITS_PER_SUBMIT = 1000
# Ignore throughput samples shorter than this to reduce timer noise (ms).
MIN_BANDWIDTH_SAMPLE_MS = 5

# ---- Bandwidth speed test --------------------------------------------------
# Same POOL_DOMAIN host. "" disables the test and uses informational estimates.
BANDWIDTH_TEST_PATH = "/api/poi/bandwidth"
BANDWIDTH_TEST_BYTES = 2048
BANDWIDTH_TEST_INTERVAL_MS = 60000
# 0 = unlimited. Otherwise every HTTP transfer is paced to this ceiling (kbps).
BANDWIDTH_LIMIT_KBPS = 0

# ---- API paths (normally unchanged) ---------------------------------------
API_REGISTER = "/api/poi/register"
API_SUBMIT = "/api/poi/submit"
API_OFFLINE = "/api/poi/offline"
API_WORKER = "/api/poi/worker"
API_INFO = "/api/poi/info"
# Empty uses API_INFO.
PROBE_PATH = ""

# ===========================================================================
# END OF CONFIGURATION - you should not need to edit below this line
# ===========================================================================

PROTOCOL_VERSION = 2
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
PLATFORM = "Terminal-" + platform.system()

# Runtime state (mirrors the Arduino sketch).
worker_id = ""
time_synced = False
registered = False
consecutive_failures = 0

last_register_ms = 0.0
last_probe_ms = 0.0
last_submit_ms = 0.0
last_status_ms = 0.0
last_bandwidth_test_ms = 0.0

# Last accepted submit. The gateway uses this evidence hash when it finishes a
# pool-observed /api/speedtest/* measurement; the pool only attests throughput
# against an evidence hash from a real accepted contribution.
last_submit_evidence = ""
last_submit_epoch = 0
last_submit_response = None

pending_units = 0
probe_count = 0
probe_bytes = 0
probe_rtt_sum = 0
download_kbps_sum = 0
upload_kbps_sum = 0
download_samples = 0
upload_samples = 0
report_counter = 0

bandwidth_test_supported = True
bandwidth_test_done = False
measured_download_ok = False
measured_upload_ok = False
measured_download_kbps = 0
measured_upload_kbps = 0


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def now_ms():
    return time.monotonic() * 1000.0


def parse_pool_domain(value):
    """Canonicalize POOL_DOMAIN into (host, port, tls, domain, valid)."""
    raw = (value or "").strip().lower()
    tls = None
    if raw.startswith("https://"):
        tls = True
        raw = raw[8:]
    elif raw.startswith("http://"):
        tls = False
        raw = raw[7:]
    raw = raw.split("/", 1)[0]

    port = None
    if raw.startswith("["):  # bracketed IPv6, e.g. [::1]:3000
        end = raw.find("]")
        host = raw[1:end] if end > 0 else raw[1:]
        rest = raw[end + 1:] if end > 0 else ""
        if rest.startswith(":"):
            try:
                port = int(rest[1:])
            except ValueError:
                port = None
    elif ":" in raw:
        host, port_text = raw.rsplit(":", 1)
        try:
            port = int(port_text)
        except ValueError:
            port = None
    else:
        host = raw

    host = host.strip()
    if tls is None:
        tls = host not in LOOPBACK_HOSTS
    if not port or port < 1 or port > 65535:
        port = 3000 if host in LOOPBACK_HOSTS else (443 if tls else 80)
    domain = "{}:{}".format(host, port)
    return host, port, tls, domain, bool(host)


def kbps_from_bytes(byte_count, elapsed_ms):
    if byte_count <= 0 or elapsed_ms < MIN_BANDWIDTH_SAMPLE_MS:
        return 0
    return int((byte_count * 8) / elapsed_ms)


def pace_transfer(byte_count, elapsed_ms):
    limit = BANDWIDTH_LIMIT_KBPS
    if limit <= 0 or byte_count <= 0:
        return
    minimum_ms = (byte_count * 8) / limit
    if minimum_ms > elapsed_ms:
        time.sleep((minimum_ms - elapsed_ms) / 1000.0)


def payload_padding(byte_count):
    return "".join(chr(ord("a") + (i % 26)) for i in range(max(0, byte_count)))


def chip_name():
    raw = "{}-{}".format(platform.machine() or "cpu", platform.system() or "os")
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in raw).strip("-")


def report_fingerprint(text):
    """SHA-256 report fingerprint, never consensus-valid PoI evidence."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def local_worker_id():
    """Pool-convention worker id: pool_domain/address.worker_name."""
    def clean(value):
        return str(value).replace("/", "_").replace(" ", "_")

    return "{}/{}.{}".format(pool_domain, clean(PAYMENT_ADDRESS), clean(WORKER_NAME))


def current_epoch():
    if time_synced:
        return int(time.time()) // POOL_EPOCH_SECONDS
    return int(now_ms() / 1000) // POOL_EPOCH_SECONDS


def ntp_offset_ms(server):
    """Return local clock offset in ms using one UDP NTP query, or None."""
    packet = b"\x1b" + b"\0" * 47
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(2.0)
    try:
        sock.sendto(packet, (server, 123))
        data, _ = sock.recvfrom(1024)
        if len(data) < 48:
            return None
        transmit = struct.unpack("!12I", data)[10]
        if transmit == 0:
            return None
        ntp_unix = transmit - 2208988800
        return int((ntp_unix - time.time()) * 1000)
    except (OSError, ValueError, struct.error):
        return None
    finally:
        sock.close()


def try_time_sync():
    global time_synced
    if time.gmtime().tm_year >= 2021:
        time_synced = True
        print("[time] system clock OK (UTC)")
        return

    servers = [s for s in (NTP_SERVER, NTP_SERVER_2, NTP_SERVER_3) if s]
    print("[time] system clock invalid; querying NTP: {}".format(
        ", ".join(servers) if servers else "none"))
    for server in servers:
        offset = ntp_offset_ms(server)
        if offset is not None and abs(offset) < 300000:
            time_synced = True
            print("[time] NTP reachable via {}, offset={} ms".format(server, offset))
            return
    time_synced = False
    print("[time] NTP sync failed; check DNS/UDP 123 or set the system clock")


# ---------------------------------------------------------------------------
# HTTP transport
# ---------------------------------------------------------------------------

class HttpResponse:
    def __init__(self, code=0, body=b""):
        self.code = code
        self.body = body if isinstance(body, bytes) else body.encode("utf-8")

    @property
    def text(self):
        return self.body.decode("utf-8", "replace")


def api_request(method, path, payload="", apply_pacing=True):
    scheme = "https" if pool_tls else "http"
    host_part = "[{}]".format(pool_host) if ":" in pool_host else pool_host
    url = "{}://{}:{}{}".format(scheme, host_part, pool_port, path)
    data = payload.encode("utf-8") if method == "POST" else None

    headers = {"Accept": "application/json", "Connection": "close"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)

    context = None
    if scheme == "https" and not POOL_TLS_VERIFY:
        context = ssl._create_unverified_context()

    started = now_ms()
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_MS / 1000.0,
                                    context=context) as response:
            result = HttpResponse(response.getcode(), response.read())
    except urllib.error.HTTPError as error:
        result = HttpResponse(error.code, error.read())
    except Exception:
        result = HttpResponse()

    elapsed = now_ms() - started
    if apply_pacing:
        sent = len(data) if data else 0
        pace_transfer(sent + len(result.body), elapsed)
    return result


# ---------------------------------------------------------------------------
# Pool operations (protocol v2, token-free worker path)
# ---------------------------------------------------------------------------

def register_worker():
    global worker_id, registered, consecutive_failures
    payload = json.dumps({
        "protocol_version": PROTOCOL_VERSION,
        "pool_domain": pool_domain,
        "worker_id": local_worker_id(),
        "operator_id": OPERATOR_ID,
        "role": WORKER_ROLE,
        "worker_name": WORKER_NAME,
        "address": PAYMENT_ADDRESS,
        "capacity_bytes": CAPACITY_BYTES,
        "declared_mbps": DECLARED_MBPS,
        "declared_capacity": DECLARED_CAPACITY,
        "client": "phantomx-terminal-miner/1.0",
        "board": chip_name(),
    }, separators=(",", ":"), ensure_ascii=False)

    print("[pool] registering worker ...")
    response = api_request("POST", API_REGISTER, payload)
    print("[pool] register HTTP {}".format(response.code))

    returned_id = ""
    if 200 <= response.code < 300:
        try:
            value = json.loads(response.text).get("worker_id", "")
            if isinstance(value, str) and len(value) >= 8:
                returned_id = value
        except (ValueError, AttributeError):
            pass

    if returned_id:
        worker_id = returned_id
    else:
        worker_id = local_worker_id()
        print("[pool] no worker_id returned; using deterministic local id")

    registered = 200 <= response.code < 300
    consecutive_failures = 0
    if registered:
        print("[pool] worker_id={}".format(worker_id))
    elif response.body:
        print("[pool] response: {}".format(response.text))


def mark_offline():
    if not worker_id:
        return
    payload = json.dumps({
        "protocol_version": PROTOCOL_VERSION,
        "worker_id": worker_id,
    }, separators=(",", ":"))
    response = api_request("POST", API_OFFLINE, payload)
    print("[pool] offline HTTP {}".format(response.code))


def run_bandwidth_test():
    global last_bandwidth_test_ms, bandwidth_test_supported, bandwidth_test_done
    global measured_download_ok, measured_upload_ok
    global measured_download_kbps, measured_upload_kbps

    last_bandwidth_test_ms = now_ms()
    if not BANDWIDTH_TEST_PATH:
        print("[bw] speed test disabled (BANDWIDTH_TEST_PATH is empty)")
        return
    if not bandwidth_test_supported:
        return

    separator = "&" if "?" in BANDWIDTH_TEST_PATH else "?"
    download_path = "{}{}bytes={}".format(
        BANDWIDTH_TEST_PATH, separator, BANDWIDTH_TEST_BYTES)
    started = now_ms()
    download = api_request("GET", download_path, "", apply_pacing=False)
    download_elapsed = now_ms() - started
    download_speed = kbps_from_bytes(len(download.body), download_elapsed)
    pace_transfer(len(download.body), download_elapsed)

    upload_payload = json.dumps({
        "protocol_version": PROTOCOL_VERSION,
        "worker_id": worker_id,
        "direction": "upload",
        "payload": payload_padding(BANDWIDTH_TEST_BYTES),
    }, separators=(",", ":"), ensure_ascii=False)
    started = now_ms()
    upload = api_request("POST", BANDWIDTH_TEST_PATH, upload_payload,
                         apply_pacing=False)
    upload_elapsed = now_ms() - started
    upload_speed = kbps_from_bytes(len(upload_payload.encode("utf-8")), upload_elapsed)
    pace_transfer(len(upload_payload.encode("utf-8")), upload_elapsed)

    download_ok = 200 <= download.code < 300
    upload_ok = 200 <= upload.code < 300
    missing = download.code in (404, 501) or upload.code in (404, 501)
    if missing and not download_ok and not upload_ok:
        bandwidth_test_supported = False
        print("[bw] endpoint unavailable; using informational estimates")
        return

    if download_ok:
        measured_download_kbps = download_speed
        measured_download_ok = True
    if upload_ok:
        measured_upload_kbps = upload_speed
        measured_upload_ok = True
    if download_ok or upload_ok:
        bandwidth_test_done = True
        print("[bw] speed: down={} kbps, up={} kbps, payload={} bytes".format(
            measured_download_kbps, measured_upload_kbps, BANDWIDTH_TEST_BYTES))
    else:
        print("[bw] speed test failed: GET {} POST {}".format(
            download.code, upload.code))


def probe_network():
    global last_probe_ms, pending_units, probe_count, probe_bytes, probe_rtt_sum
    global download_kbps_sum, download_samples

    last_probe_ms = now_ms()
    path = PROBE_PATH or API_INFO
    started = now_ms()
    response = api_request("GET", path)
    rtt = int(now_ms() - started)

    if 200 <= response.code < 300:
        probe_count += 1
        probe_bytes += len(response.body)
        probe_rtt_sum += rtt
        down_kbps = kbps_from_bytes(len(response.body), rtt)
        download_kbps_sum += down_kbps
        download_samples += 1

        units = 1 + min(len(response.body) // 1024, 10)
        pending_units = min(pending_units + units, MAX_UNITS_PER_SUBMIT)
        print("[poi] probe OK rtt={}ms bytes={} down={} kbps units={}".format(
            rtt, len(response.body), down_kbps, pending_units))
    else:
        print("[poi] probe failed HTTP {}".format(response.code))


def submit_work():
    global last_submit_ms, pending_units, probe_count, probe_bytes, probe_rtt_sum
    global download_kbps_sum, download_samples, upload_kbps_sum, upload_samples
    global report_counter, registered
    global last_submit_evidence, last_submit_epoch, last_submit_response

    if pending_units == 0:
        print("[poi] no units to submit yet")
        return
    epoch = current_epoch()
    if not time_synced and REQUIRE_TIME_SYNC:
        print("[poi] skipping submit: clock not synced")
        return

    avg_rtt = probe_rtt_sum // probe_count
    avg_download = (download_kbps_sum // download_samples) if download_samples else 0
    avg_upload = (upload_kbps_sum // upload_samples) if upload_samples else 0
    report_download = measured_download_kbps if measured_download_ok else avg_download
    report_upload = measured_upload_kbps if measured_upload_ok else avg_upload
    report_counter += 1
    nonce = "{}.{}.{}".format(
        int(time.time() * 1000), time.time_ns() % 1000000, report_counter)
    digest_input = "|".join([
        "PHX/poi/worker-report/v1",
        worker_id,
        str(epoch),
        str(pending_units),
        str(probe_count),
        str(probe_bytes),
        str(avg_rtt),
        str(report_download),
        str(report_upload),
        nonce,
    ])
    evidence_hash = report_fingerprint(digest_input)

    payload = json.dumps({
        "protocol_version": PROTOCOL_VERSION,
        "worker_id": worker_id,
        "epoch": epoch,
        "units": pending_units,
        "evidence_hash_hex": evidence_hash,
        "meta": {
            "probes": probe_count,
            "bytes": probe_bytes,
            "rtt_ms": avg_rtt,
            "download_kbps": report_download,
            "upload_kbps": report_upload,
            "platform": PLATFORM,
        },
    }, separators=(",", ":"), ensure_ascii=False)

    print("[poi] submitting epoch={} units={} down={} kbps up={} kbps ({})".format(
        epoch, pending_units, report_download, report_upload,
        "speed test" if bandwidth_test_done else "estimates"))
    last_submit_ms = now_ms()
    started = now_ms()
    response = api_request("POST", API_SUBMIT, payload)
    elapsed = now_ms() - started
    print("[poi] submit HTTP {}".format(response.code))

    if 200 <= response.code < 300:
        upload_kbps = kbps_from_bytes(len(payload.encode("utf-8")), elapsed)
        last_submit_evidence = evidence_hash
        last_submit_epoch = epoch
        last_submit_response = response.text
        pending_units = 0
        probe_count = 0
        probe_bytes = 0
        probe_rtt_sum = 0
        download_kbps_sum = 0
        download_samples = 0
        upload_kbps_sum = upload_kbps
        upload_samples = 1 if upload_kbps > 0 else 0
    elif response.code in (401, 404, 409):
        print("[pool] worker no longer accepted; re-registering")
        registered = False
    if response.body:
        print("[poi] response: {}".format(response.text))


def refresh_status():
    global last_status_ms
    last_status_ms = now_ms()
    path = "{}?worker_id={}".format(API_WORKER, worker_id)
    response = api_request("GET", path)
    if response.code != 200:
        print("[pool] status HTTP {}".format(response.code))
        return
    try:
        data = json.loads(response.text)
    except ValueError:
        print("[pool] status: invalid JSON")
        return
    units = int(data.get("share_units", 0) or 0)
    estimated = int(data.get("estimated_reward_atoms", 0) or 0)
    paid = int(data.get("paid_atoms", 0) or 0)
    print("[pool] status: units={} estimated_atoms={} paid_atoms={}".format(
        units, estimated, paid))


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def main():
    global pool_host, pool_port, pool_tls, pool_domain
    global last_register_ms, last_probe_ms, last_submit_ms, last_status_ms
    global last_bandwidth_test_ms, pending_units

    once = "--once" in sys.argv[1:]
    pool_host, pool_port, pool_tls, pool_domain, valid = parse_pool_domain(POOL_DOMAIN)

    print()
    print("===================================================")
    print(" PhantomX Terminal PoI Worker")
    print(" Platform: {} | Host: {}".format(PLATFORM, chip_name()))
    print(" Pool: {} ({})".format(pool_domain, "HTTPS" if pool_tls else "HTTP"))
    print(" NOTE: local reports are not consensus-valid PoI evidence.")
    print("===================================================")

    if not valid:
        print("[fatal] POOL_DOMAIN is empty or invalid")
        return 1
    if not pool_tls and pool_host not in LOOPBACK_HOSTS:
        print("[warning] plain HTTP on a public pool; use https:// in POOL_DOMAIN")
    if not POOL_TLS_VERIFY and pool_tls and pool_host not in LOOPBACK_HOSTS:
        print("[warning] certificate verification is off on a public pool")

    try_time_sync()
    register_worker()
    if once:
        if not registered:
            return 1
        run_once_body()
        return 0

    last_register_ms = now_ms()
    last_probe_ms = now_ms()
    last_submit_ms = now_ms()
    last_status_ms = now_ms()
    last_bandwidth_test_ms = now_ms()

    try:
        while True:
            if not registered:
                if now_ms() - last_register_ms >= 5000:
                    register_worker()
                    last_register_ms = now_ms()
                time.sleep(0.25)
                continue

            if now_ms() - last_probe_ms >= PROBE_INTERVAL_MS:
                probe_network()
            if now_ms() - last_bandwidth_test_ms >= BANDWIDTH_TEST_INTERVAL_MS:
                run_bandwidth_test()
            if now_ms() - last_submit_ms >= SUBMIT_INTERVAL_MS:
                submit_work()
            if now_ms() - last_status_ms >= STATUS_INTERVAL_MS:
                refresh_status()
            time.sleep(0.25)
    except KeyboardInterrupt:
        print()
        print("[pool] stopping; sending offline notice")
        mark_offline()
    return 0


def run_once_body():
    """One immediate probe/test/submit/status cycle after registration."""
    probe_network()
    if BANDWIDTH_TEST_PATH:
        run_bandwidth_test()
    if pending_units:
        submit_work()
    refresh_status()


if __name__ == "__main__":
    sys.exit(main())
