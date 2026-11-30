# PhantomX Multi PoI Miner

This folder provides four **PhantomX Proof of Internet (PoI) worker** frontends: an Arduino sketch for ESP boards, a dependency-free Python CLI for terminals, a cloud-mining-style browser dashboard, and a router/NAS gateway that runs the worker continuously and serves the dashboard. All use the same token-free protocol v2 worker API, probes, bandwidth logic, and report format.

> **Read this first:** the ESP32 sketch and terminal CLI report local, self-observed network activity and do **not** self-attest consensus-valid PhantomX PoI evidence. The gateway and browser additionally trigger a real pool-observed `/api/speedtest/*` chain; the pool counts those bytes and Core attests the accepted measurement. No client guarantees rewards. See [Pool API and evidence semantics](docs/POOL_API.md).

## Features

- Wi-Fi STA connection with an optional second network fallback.
- PhantomX pool protocol v2: `register`, `submit`, `offline`, and worker status.
- Network probing (latency and transferred bytes) against the pool or a custom path.
- Bandwidth sampling: automatic estimates, an optional known-payload test, and a pool-observed `/api/speedtest/*` chain in the gateway/browser for verified `PoI Power`.
- Live speed display on Serial Monitor and an optional `BANDWIDTH_LIMIT_KBPS` transfer ceiling.
- NTP time sync with Google/Cloudflare fallback servers and an optional LAN NTP slot.
- Report fingerprint (SHA-256 via mbedtls when available), clearly labeled as a report digest, not proof.
- Deterministic local worker ID if the pool does not return one.
- Automatic Wi-Fi reconnection and worker re-registration.
- Status LED with distinct blink patterns for Wi-Fi, registration, and normal operation.
- No external Arduino libraries required.
- Python terminal client (`terminal/poi_miner.py`) for Linux, Raspberry Pi, macOS, and Android Termux; no wallet app required.
- Browser dashboard (`browser/index.html`) with a cloud-mining-style UI and no external libraries.
- Router/NAS gateway (`gateway/poi_gateway.py`) that serves the dashboard, proxies pool APIs, and mines in the background.

## Supported boards

The same sketch compiles for the Arduino-ESP32 and Arduino-ESP8266 cores:

| Family | Examples | Notes |
|---|---|---|
| ESP32 | ESP32-WROOM-32, ESP32-WROVER | Reference platform |
| ESP32-C3 | ESP32-C3-DevKitM-1, C3 supermini | USB/JTAG variants need the right board package |
| ESP32-S3 | ESP32-S3-DevKitC, S3 supermini | Native USB boards may need "USB CDC On Boot" enabled |
| ESP32-C6 / H2 | DevKit boards | Works through the generic `ESP32S3`/`ESP32C6` board entry |
| LOLIN32 / Wemos D1 mini32 | LOLIN32, D1 mini32 | Active-low built-in LED, already the default |
| ESP8266 | LOLIN/Wemos D1 mini, NodeMCU | Use Arduino-ESP8266 core 3.x or newer for `setInsecure()` |

Details and pin notes: [Board support](docs/BOARD_SUPPORT.md).

## Requirements

1. Arduino IDE 2.x, arduino-cli, or PlatformIO.
2. The appropriate board core installed (see [Flashing](docs/FLASHING.md)).
3. A 2.4 GHz Wi-Fi network with reachability to the pool host, plus NTP access (public servers or a LAN NTP server) for time sync.
4. A running PhantomX MiningPool endpoint (local/regtest is ideal for first tests).
5. A valid bech32m PHX payout address that you control.
6. For the terminal or gateway client: Python 3.8+ on any host with network access (standard library only).
7. For the browser dashboard: a modern browser; gateway mode is recommended to avoid CORS and tab throttling.

## Quick start

1. Open `ESP32-Miner.ino` in the Arduino IDE.
2. In the **CONFIGURATION** block at the top, set:
   - `WIFI_SSID` and `WIFI_PASSWORD`
   - `POOL_DOMAIN` (single setting, e.g. `127.0.0.1:3000` or `https://pool.example.com`)
   - `WORKER_NAME` and `PAYMENT_ADDRESS`
   - Optional: `BANDWIDTH_TEST_PATH` / `BANDWIDTH_LIMIT_KBPS` if your pool supports a speed-test endpoint or you need a transfer ceiling
3. Select your board and port, then upload.
4. Open the Serial Monitor at **115200 baud**.
5. Confirm the log shows `wifi connected`, `time NTP sync OK`, and `register HTTP 2xx`.

Full field-by-field reference: [Configuration](docs/CONFIGURATION.md). Other frontends: [Terminal client](terminal/README.md), [Browser dashboard](browser/README.md), [Router/NAS gateway](gateway/README.md).

Typical serial output:

```text
===================================================
 PhantomX ESP PoI Miner
 Platform: ESP32 | Chip: ESP32-C3
 Pool: 127.0.0.1:3000 (HTTP)
 NOTE: local reports are not consensus-valid PoI evidence.
===================================================
[wifi] connecting to 'HomeNetwork' ...
[wifi] connected, IP=192.168.1.42, RSSI=-57 dBm
[time] NTP sync OK (UTC)
[pool] registering worker ...
[pool] register HTTP 200
[pool] worker_id=9f3c...
[poi] probe OK rtt=12ms bytes=184 down=122 kbps units=1
[bw] speed: down=1843 kbps, up=1204 kbps, payload=2048 bytes
[poi] submitting epoch=29384122 units=6 down=1843 kbps up=1204 kbps (speed test)
[poi] submit HTTP 200
```

## Files

```text
ESP32-Miner/
├── ESP32-Miner.ino          # Main sketch; all settings are at the top
├── README.md                # This file
├── terminal/
│   ├── poi_miner.py         # Dependency-free Python CLI worker
│   └── README.md            # Termux/Linux/Raspberry Pi usage
├── browser/
│   ├── index.html           # Cloud-mining-style worker dashboard
│   └── README.md            # Browser and gateway-mode usage
├── gateway/
│   ├── poi_gateway.py       # Router/NAS HTTP gateway and background worker
│   └── README.md            # OpenWrt/NAS/systemd deployment notes
└── docs/
    ├── BOARD_SUPPORT.md     # Board matrix, LED pins, power and USB notes
    ├── CONFIGURATION.md     # Every setting explained
    ├── FLASHING.md          # Arduino IDE, arduino-cli and PlatformIO steps
    ├── POOL_API.md          # v2 endpoints, payloads, epoch/units and evidence rules
    └── TROUBLESHOOTING.md   # Common problems and fixes
```

## Safety and authorized use

- Only connect to a pool you operate or have explicit permission to use.
- Never commit real Wi-Fi passwords or payout addresses to a public repository. Use placeholder values in git and fill them in locally before flashing.
- TLS is required outside loopback/regtest. `POOL_TLS_VERIFY = true` verifies automatically with the core's built-in CA bundle; `false` accepts any certificate (local/testing only). No PEM file is used. On cores without a built-in bundle (older ESP32, ESP8266) the sketch warns and falls back to accepting any certificate.
- Double-check `PAYMENT_ADDRESS`. A typo means lost rewards; nobody can recover them.
- This project makes no profitability claim. An ESP board contributes tiny amounts of network work and is intended for learning and testing.

## Relation to PhantomX

PhantomX is a C++20 Layer 1 blockchain using pool-observed PoI work, independent verifier attestation, and BFT finalization. This folder contains a peripheral client for that system; it does not change consensus rules and does not create blocks, attestations, or valid PoI evidence by itself.

All documentation in this folder is written in English, consistent with the repository-wide documentation rule.
