# PhantomX ESP Miner — English summary and description

Copy any section below directly into GitHub or an upload form. All text is in English.

## GitHub "About" description (recommended, under 350 characters)

PoI worker frontends for PhantomX pools: ESP32/ESP8266 sketch, Python CLI, browser dashboard, and router/NAS gateway. Token-free v2 API, NTP, bandwidth tests, TLS; local work only, not verifier-attested evidence.

## Short summary

The PhantomX PoI Miner project provides four frontends for the same network Proof-of-Internet worker protocol: a single-file Arduino sketch for ESP32-family and ESP8266 boards, a dependency-free Python CLI for terminals, a browser dashboard, and a router/NAS gateway. All register with a PhantomX MiningPool through the token-free protocol v2 worker API, probe the pool, measure download and upload throughput, and submit local work units on each pool epoch. Setup is intentionally minimal: one `POOL_DOMAIN`, a worker name, and a bech32m payout address. The ESP32 sketch and terminal CLI do not self-attest consensus-valid PoI evidence; the gateway and browser trigger pool-observed, Core-attested measurements for verified PoI Power. No client guarantees rewards.

## Long description

The PhantomX PoI Miner project provides four small frontends for a PhantomX MiningPool: an Arduino sketch for ESP boards, a Python CLI for Linux, Raspberry Pi, macOS, and Android Termux, a browser dashboard, and a router/NAS gateway. The sketch ships as one `.ino` file with no external Arduino libraries, so it can be flashed from Arduino IDE, arduino-cli, or PlatformIO. The CLI and gateway use only the Python standard library. The dashboard is a single HTML file with no framework or build step.

Configuration lives at the top of the sketch. Wi-Fi credentials, one `POOL_DOMAIN`, a worker name, and a bech32m payout address are all that is required. `POOL_DOMAIN` is canonicalized to lowercase `host:port` and determines the host, port, and TLS mode: loopback addresses default to plain HTTP on port 3000, while other hosts default to HTTPS on port 443.

After connecting, the sketch synchronizes UTC time through up to three NTP servers (Google, Cloudflare, and an optional LAN server), registers through the token-free protocol v2 worker API (`/api/poi/register`), repeatedly probes `/api/poi/info`, and submits accumulated work units each epoch. Worker status is read from `/api/poi/worker`.

Bandwidth is reported in two ways: automatic estimates derived from probe responses and accepted submissions, and an optional real throughput test against `/api/poi/bandwidth` using a known-size payload. Results are printed live on the Serial Monitor and included as informational `meta` fields in each submission. An optional `BANDWIDTH_LIMIT_KBPS` ceiling paces every HTTP transfer. TLS verification uses the Arduino-ESP32 core's built-in CA bundle automatically when the core supports it, so no PEM certificate file is needed.

Supported boards include ESP32, ESP32-C3, ESP32-S3, ESP32-C6/H2, LOLIN32, and ESP8266-class boards. Board-specific LED, power, and USB notes are included in the documentation.

The Python terminal client mirrors the sketch's protocol, payloads, bandwidth logic, and SHA-256 report fingerprint. It needs no wallet app, only a payout address string, and runs with `python3 terminal/poi_miner.py` or `--once` for a single test cycle.

The browser dashboard uses the same API and report format, presented as a cloud-mining-style worker console. For continuous operation it is served by the router/NAS gateway, which proxies `/api/poi/*` and `/api/speedtest/*` to avoid CORS and runs the worker in a background thread even when no browser tab is open. The gateway and browser also run the pool's real `/api/speedtest/*` challenge chain after an accepted submit, so verified PoI Power values are derived from pool-counted bytes instead of self-reported estimates. The dashboard must display PoI Power only from fresh pool/Core-derived values, and Current Effort only from finalized pool blocks. This makes an unused OpenWrt router, NAS, mini PC, or Raspberry Pi a practical always-on worker host.

Important scope: the ESP32 sketch and terminal CLI report local self-observed activity and cannot sign or attest their own measurements. The gateway and browser trigger pool-observed, Core-attested measurements, but none of the four frontends signs its own evidence or guarantees rewards. Verifier-issued challenges and independent attestation are required by PhantomX consensus and are deliberately outside these peripheral clients. The pool, not the client, refreshes the Core participant and sends `poi_session_heartbeat` after its own certificate verification; clients need only `POOL_DOMAIN` and never receive Core RPC credentials. TLS verification remains enabled by default for non-loopback pools; loopback harness traffic uses HTTP.

## Mobile and terminal scope

Verbatim owner correction (retained by request):

> "android dan ios bisa hanya saja belum di impelementasikan, kalau android tidak ada wallet masih bisa lewat terminal"

Android and iOS frontends are not implemented. The Python terminal client runs on Android Termux without a wallet app.

## Feature bullets

- Wi-Fi STA connection with an optional second network fallback
- One pool setting (`POOL_DOMAIN`) for host, port, and TLS mode
- PhantomX protocol v2 worker endpoints: register, submit, offline, worker status
- NTP time sync with Google and Cloudflare fallbacks, plus an optional LAN server
- Automatic bandwidth estimates plus a pool-observed `/api/speedtest/*` chain in the gateway/browser for verified `PoI Power`
- Live download/upload speed on the Serial Monitor and an optional transfer rate limit
- TLS verification via the core's built-in CA bundle when available, with no PEM file; older cores fall back to insecure mode and must be labeled as such
- SHA-256 report fingerprint when mbedtls is available, clearly labeled as a digest
- Deterministic local worker ID when the pool does not return one
- Automatic Wi-Fi reconnection and worker re-registration
- Status LED patterns for Wi-Fi, registration, and normal operation
- No external Arduino library dependencies
- Dependency-free Python terminal client for Linux, Raspberry Pi, macOS, and Android Termux
- Cloud-mining-style browser dashboard with live stats and a worker console
- Router/NAS gateway that serves the dashboard, proxies pool APIs, and mines continuously

## Suggested repository topics

`arduino`, `esp32`, `esp8266`, `phantomx`, `proof-of-internet`, `poi`, `miner`, `blockchain`, `wifi`, `iot`, `embedded`, `ntp`, `tls`, `browser`, `openwrt`, `nas`, `router`
