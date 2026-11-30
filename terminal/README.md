# PhantomX Terminal PoI Worker

`poi_miner.py` is a dependency-free Python client for PhantomX MiningPools. It
uses the same token-free protocol v2 worker API and the same report format as
the ESP32 Arduino sketch, but runs wherever Python 3 is available.

## Platforms

| Platform | Notes |
|---|---|
| Linux / Raspberry Pi | Recommended terminal setup. Uses the system CA bundle for HTTPS. |
| macOS | Works with the system Python or a Homebrew Python. |
| Android (Termux) | `pkg install python ca-certificates`, then run the script. Use `termux-wake-lock` and keep it in the foreground; Android Doze can stop background processes. |
| iOS | No local persistent miner is available. Use an SSH client to run this script on another machine, or Shortcuts for occasional HTTP requests. |

A wallet app is **not** required to submit work. The payout address is just a
string in the registration payload.

## Configuration

Edit the `CONFIGURATION` block at the top of `poi_miner.py` before running:

- `POOL_DOMAIN` — the only pool setting, e.g. `127.0.0.1:3000` or `https://pool.example.com`
- `POOL_TLS_VERIFY` — `True` verifies with the system CA bundle; `False` accepts any certificate (local/testing only)
- `WORKER_NAME` and `PAYMENT_ADDRESS`
- `PROBE_INTERVAL_MS`, `SUBMIT_INTERVAL_MS`, `STATUS_INTERVAL_MS`, `POOL_EPOCH_SECONDS`
- `BANDWIDTH_TEST_PATH`, `BANDWIDTH_TEST_BYTES`, `BANDWIDTH_LIMIT_KBPS`

## Run

```bash
python3 poi_miner.py
```

One immediate probe/test/submit/status cycle, then exit:

```bash
python3 poi_miner.py --once
```

Stop with `Ctrl+C`; the client sends `POST /api/poi/offline` before exiting.

## What it does

1. Checks the UTC clock and optionally queries NTP servers.
2. Registers through `POST /api/poi/register` with canonical `host:port`.
3. Probes `GET /api/poi/info` on an interval and accumulates local work units.
4. Optionally runs a real throughput test against `/api/poi/bandwidth`.
5. Submits units with `POST /api/poi/submit`, including informational bandwidth `meta` and a SHA-256 report fingerprint.
6. Reads accounting from `GET /api/poi/worker`.

## Scope

This client reports local, self-observed activity. It does **not** create
consensus-valid PhantomX PoI evidence, cannot sign or attest measurements, and
does not guarantee rewards. Verifier-issued challenges and independent
attestation are required by PhantomX consensus and are outside this client.

See also [../docs/POOL_API.md](../docs/POOL_API.md) and
[../docs/TROUBLESHOOTING.md](../docs/TROUBLESHOOTING.md).
