# PhantomX Browser Worker Dashboard

`index.html` is a single-file, cloud-mining-style dashboard for a PhantomX
Proof-of-Internet worker. It uses the same token-free protocol v2 worker API,
payloads, work units, bandwidth logic, and SHA-256 report fingerprint as the
ESP32 sketch and the Python CLI. It has no external libraries, frameworks, or
build step.

> **Read this first:** this is a local worker dashboard, **not** a hosted
> cloud-mining service. It reports local work and can trigger a real
> pool-observed `/api/speedtest/*` measurement that Core attests. The dashboard
> itself does not sign evidence and cannot guarantee rewards.

## Two modes

### 1. Gateway mode (recommended)

Run [`../gateway/poi_gateway.py`](../gateway/poi_gateway.py) on a router, NAS,
Raspberry Pi, or mini PC, then open the dashboard. The gateway serves this page,
proxies `/api/poi/*` and `/api/speedtest/*` to the pool, and runs the worker continuously in a thread.
The dashboard automatically detects `/api/gateway/status` and mirrors the
gateway worker instead of mining in the tab.

```bash
python3 ../gateway/poi_gateway.py
# open http://<gateway-host>:8080/
```

In this mode the worker settings panel is locked, because the gateway owns the
configuration. Start, stop, probe, and speed test buttons control the gateway.

### 2. Direct browser mode (experimental)

Open `index.html` directly or serve it with any static HTTP server:

```bash
python3 -m http.server 8000
# open http://localhost:8000/index.html
```

Set **API base** to a URL that serves the `/api/poi/*` endpoints. If the pool
does not send permissive CORS headers, the browser will block direct requests;
use gateway mode instead. Browser tabs are also throttled when hidden, so
continuous mining should run on the router/NAS gateway.

## Configuration

Settings are entered in the dashboard and saved in `localStorage`:

| Field | Meaning |
|---|---|
| API base | Empty = same origin (gateway). Example: `http://192.168.1.1:8080` |
| Pool domain | One field for host and port, e.g. `127.0.0.1:3000` or `https://pool.example.com` |
| Worker name | Local worker label |
| Payout address | bech32m PHX address; a wallet app is not required |
| Bandwidth limit | kbps ceiling for HTTP transfers; `0` means unlimited |

## What it does

1. Registers with `POST /api/poi/register`.
2. Probes `GET /api/poi/info`, accumulating bounded work units.
3. Optionally tests throughput with `GET`/`POST /api/poi/bandwidth`.
4. Submits units with `POST /api/poi/submit`, including informational `meta`
   and a SHA-256 report fingerprint.
5. After an accepted submit, runs the real `/api/speedtest/*` challenge chain so
   the pool can verify throughput for `PoI Power`. Display PoI Power only from
   fresh pool/Core-derived values; display Current Effort only from finalized
   pool blocks.
6. Reads accounting from `GET /api/poi/worker`.
7. Sends `POST /api/poi/offline` when the gateway worker stops.
8. Mirrors `PoI Power` and `Current Effort` from pool `/api/status` (through
   the gateway proxy, or directly when CORS permits). Both fields stay
   `Not Available` unless the pool supplies fresh, authoritative values.

## Scope

This dashboard cannot sign or attest measurements. Verifier-issued challenges
and independent attestation are required by PhantomX consensus and are outside
this peripheral client. See [../docs/POOL_API.md](../docs/POOL_API.md).
