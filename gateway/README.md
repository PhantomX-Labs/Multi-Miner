# PhantomX Router / NAS Gateway

`poi_gateway.py` is a small standard-library Python service for an always-on
router, NAS, mini PC, or Raspberry Pi. It combines three functions:

1. Serves the cloud-mining-style dashboard from [`../browser/index.html`](../browser/index.html).
2. Proxies `/api/poi/*` and `/api/speedtest/*` to `POOL_DOMAIN`, so the browser has no CORS problem.
3. Runs the same worker logic as [`../terminal/poi_miner.py`](../terminal/poi_miner.py)
   in a thread, so mining continues even when no browser tab is open.

> **Read this first:** this is a local worker gateway, not a hosted
> cloud-mining service. It does not self-attest evidence; it triggers
> pool-observed `/api/speedtest/*` measurements that Core attests. Rewards are
> not guaranteed.

## Requirements

- Python 3.8+ with the standard library. On OpenWrt this usually means
  installing `python3` and `ca-certificates` (often via `opkg` or Entware).
- Network reachability to the pool host, UDP 123 for NTP if the system clock is
  not already sane, and permission to listen on `GATEWAY_PORT`.
- Copy the whole `ESP32-Miner` folder to the device: the gateway imports the
  terminal client and serves the browser dashboard from sibling directories.

## Configuration

Edit the `CONFIGURATION` block near the top of `poi_gateway.py`:

| Setting | Meaning |
|---|---|
| `GATEWAY_PORT`, `GATEWAY_BIND` | Dashboard/proxy listen port and address; default `8080`, `0.0.0.0`. Use `GATEWAY_BIND=127.0.0.1` for local verification; require auth/reverse proxy for LAN exposure. |
| `POOL_DOMAIN` | The only pool setting, e.g. `127.0.0.1:3000` or `https://pool.example.com` |
| `POOL_TLS_VERIFY` | Verify with system CA bundle; `False` only for local/self-signed pools |
| `WORKER_NAME`, `PAYMENT_ADDRESS` | Worker label and bech32m PHX payout address |
| `PROBE_INTERVAL_MS`, `SUBMIT_INTERVAL_MS`, `STATUS_INTERVAL_MS` | Worker timing |
| `BANDWIDTH_TEST_*`, `BANDWIDTH_LIMIT_KBPS` | Informational known-payload test and optional transfer ceiling |
| `POOL_SPEEDTEST_ENABLED`, `POOL_SPEEDTEST_INTERVAL_MS` | Pool-observed `/api/speedtest/*` measurement used by dashboard `PoI Power`; default `150000` ms, must stay below the `180000` ms TTL. Phases are paced over 1.2 s with 64 × 1 MiB uploads. |
| `AUTO_START` | Start mining when the gateway starts |

A wallet app is not required; the payout address is just a string in the
registration payload.

## Run

```bash
cd ESP32-Miner
python3 gateway/poi_gateway.py
```

Open `http://<router-or-nas-ip>:8080/` from any browser on the LAN. The
dashboard detects gateway mode automatically and mirrors the running worker.

Useful endpoints:

| Endpoint | Purpose |
|---|---|
| `/` | Dashboard |
| `/api/gateway/status` | Worker state, counters, recent log lines, and mirrored pool/Core `poi_power_display`, `poi_measurement_status`, `poi_measurement_ts`, `current_effort` |
| `POST /api/gateway/start` | Start worker |
| `POST /api/gateway/stop` | Stop worker and send offline notice |
| `POST /api/gateway/probe` | Force one network probe |
| `POST /api/gateway/speedtest` | Force one pool-observed speed test (`PoI Power`) |
| `POST /api/gateway/estimate` | Force one informational known-payload estimate |
| `/api/poi/*`, `/api/speedtest/*` | Transparent proxy to the configured pool |

Press `Ctrl+C` to stop the gateway; it stops the worker and sends an offline
notice first.

## Autostart examples

For a systemd mini PC or NAS:

```ini
[Unit]
Description=PhantomX PoI Gateway
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/ESP32-Miner
ExecStart=/usr/bin/python3 /opt/ESP32-Miner/gateway/poi_gateway.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

For OpenWrt, place an equivalent script in `/etc/init.d/` and enable it with
`/etc/init.d/phx-gateway enable`. Allow `GATEWAY_PORT` through the LAN firewall
only; do not expose the dashboard to the public internet.

## Operational notes

- Routers with very small flash/RAM may not have Python; use a NAS, mini PC,
  Raspberry Pi, or an OpenWrt image with Python/Entware instead.
- Keep the system clock synchronized; NTP servers default to Google and
  Cloudflare, with an optional third server in the terminal client.
- The gateway automatically runs a real pool-observed `/api/speedtest/*` chain
  after the first accepted submit and every 150 seconds (2.5 minutes) after
  that. This stays inside Core's 180-second verified-measurement TTL. The
  download/upload phases use a fixed observation window so a fast loopback
  link cannot finish in under the pool's 50 ms minimum interval. The pool
  counts the bytes, so client-reported Mbps never become `PoI Power`.
- The gateway does not calculate or estimate `PoI Power` or `Current Effort`.
  It mirrors only pool-derived values from `/api/status`: a verified, fresh
  sample is required before `PoI Power` is shown, and `Current Effort` comes
  only from finalized pool blocks.
- If the pool rejects local/private measurement sources, `PoI Power` stays
  `Not Available`. The current local harness sets
  `speedtest.allow_private_clients: true` and the gateway at
  `http://127.0.0.1:8080/` has an `accepted` pool-observed measurement.
  Public pools must keep it false.
- If the pool does not implement `/api/poi/bandwidth`, the informational
  fallback estimate remains available through `/api/gateway/estimate`.
- TLS verification uses the operating system CA bundle. Set
  `POOL_TLS_VERIFY = False` only for a local/regtest pool with a self-signed
  certificate.
- This gateway makes no profitability claim and does not change consensus
  rules. See [../docs/POOL_API.md](../docs/POOL_API.md) and
  [../docs/TROUBLESHOOTING.md](../docs/TROUBLESHOOTING.md).
