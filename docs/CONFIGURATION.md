# Configuration

All settings live in the `CONFIGURATION` block at the top of `ESP32-Miner.ino`. Edit them before uploading; there is no runtime config file or web portal.

## Wi-Fi (required)

| Constant | Example | Description |
|---|---|---|
| `WIFI_SSID` | `"HomeNetwork"` | SSID of the 2.4 GHz network. Must be set. |
| `WIFI_PASSWORD` | `"<wifi-password>"` | WPA/WPA2 passphrase. Must be set locally; never commit a real password. |
| `WIFI_SSID_2` | `"Fallback"` | Optional second network. Leave `""` to disable. |
| `WIFI_PASSWORD_2` | `"<fallback-password>"` | Passphrase for the second network. |

The sketch tries the primary network first, then the fallback. Both use station (STA) mode; it does not create an access point.

## Pool connection

There is exactly **one** pool setting: `POOL_DOMAIN`. Host, port, TLS mode, and the `pool_domain` registration field are all derived from it, matching the same convention used by the Qt and CLI miners.

| Constant | Default | Description |
|---|---|---|
| `POOL_DOMAIN` | `"127.0.0.1:3000"` | **Only pool field.** Host and optional port of the MiningPool API. |
| `POOL_TLS_VERIFY` | `true` | `true` verifies automatically with the core's built-in CA bundle when available (no PEM). Older cores without a bundle fall back to `setInsecure()` and must be treated as insecure. `false` accepts any certificate (local/testing only). |

Accepted forms of `POOL_DOMAIN`:

| Value | Resulting scheme | Port | Sent as `pool_domain` |
|---|---|---:|---|
| `"127.0.0.1:3000"` | HTTP (loopback) | 3000 | `127.0.0.1:3000` |
| `"localhost:8080"` | HTTP (loopback) | 8080 | `localhost:8080` |
| `"pool.example.com"` | HTTPS | 443 | `pool.example.com:443` |
| `"pool.example.com:8443"` | HTTPS | 8443 | `pool.example.com:8443` |
| `"http://192.168.1.50:8080"` | HTTP | 8080 | `192.168.1.50:8080` |
| `"https://pool.example.com"` | HTTPS | 443 | `pool.example.com:443` |

Rules:

- Values are lowercased and canonicalized to `host:port` before being sent to the pool.
- With no scheme, loopback hosts (`localhost`, `127.0.0.1`, `::1`) default to HTTP port 3000; every other host defaults to HTTPS port 443.
- An explicit scheme overrides the default, but HTTPS is still required outside loopback/regtest. The sketch prints a warning if certificate verification is disabled on a public host.
- A trailing path is stripped; the API paths are fixed under `/api/poi/`.

### TLS without any PEM file

There is no PEM string and no extra certificate file in this project.

| `POOL_TLS_VERIFY` | Behavior |
|---|---|
| `true` (default) | Uses the Arduino-ESP32 core's built-in Mozilla CA bundle when the core provides `useBuiltinCACertBundle()` (recent 3.3.x cores). No PEM, no per-pool setup. Log: `[tls] using built-in CA bundle (automatic)`. |
| `false` | Calls `setInsecure()`. Accepts any certificate; simplest path for a local or self-signed pool. |

When `POOL_TLS_VERIFY = true` but the core has no built-in bundle (older ESP32 cores and ESP8266), the sketch logs `[tls] no automatic CA bundle; accepting any certificate` and uses `setInsecure()` so the device still connects. Upgrade to a recent Arduino-ESP32 core to get automatic verification.

A built-in bundle only trusts public certificate authorities. It cannot validate a private CA or a self-signed pool certificate; use `POOL_TLS_VERIFY = false` for those. TLS verification also needs a correct clock, so NTP must sync first.

Do not set `POOL_HOST`, `POOL_PORT`, `POOL_USE_TLS`, `POOL_TLS_ALLOW_INSECURE`, `POOL_ROOT_CA_PEM`, `POOL_PATH_PREFIX`, or any CA file; those settings no longer exist.

## Worker identity

| Constant | Description |
|---|---|
| `WORKER_NAME` | Human-readable name shown on the pool dashboard. Keep it unique per device. |
| `PAYMENT_ADDRESS` | Your bech32m PHX address. Verify it carefully; it cannot be changed from the serial monitor. |
| `DECLARED_CAPACITY` | Informational tag sent as `declared_capacity`. It is not proof of capacity and does not earn rewards. |
| `OPERATOR_ID` | Required pool registration field; default `phantomx-miner`. |
| `WORKER_ROLE` | Required pool registration field; use `poi_worker`. |
| `CAPACITY_BYTES` / `DECLARED_MBPS` | Pool registration capacity hints (default `1 MiB` and `100`); informational only. |
| Worker ID | Derived as `pool_domain/address.worker_name` when the pool does not return one. |

If the registration response contains a `worker_id`, the sketch uses it. Otherwise it derives a deterministic 64-hex ID from the chip ID, worker name, and payout address. A deterministic ID keeps repeated flashes of the same device recognizable by the pool.

## Timing and work

| Constant | Default | Description |
|---|---|---|
| `WIFI_CONNECT_TIMEOUT_MS` | `20000` | Time allowed per Wi-Fi association attempt. |
| `RECONNECT_INTERVAL_MS` | `5000` | Delay between Wi-Fi/re-registration retries. |
| `PROBE_INTERVAL_MS` | `10000` | How often a network probe request is sent. |
| `SUBMIT_INTERVAL_MS` | `60000` | How often accumulated units are submitted. |
| `STATUS_INTERVAL_MS` | `60000` | How often the worker dashboard is polled. |
| `HTTP_TIMEOUT_MS` | `10000` | Socket timeout for each HTTP request. |
| `POOL_EPOCH_SECONDS` | `600` | Epoch length used to compute `epoch = unix_time / 600`. Must match the pool. |
| `REQUIRE_TIME_SYNC` | `true` | If `true`, shares are skipped until NTP succeeds. |
| `NTP_SERVER` | `"time.google.com"` | Primary NTP server for epoch calculation and TLS validation. |
| `NTP_SERVER_2` | `"time.cloudflare.com"` | First fallback, tried if the primary does not answer. Use `""` to disable. |
| `NTP_SERVER_3` | `""` | Second fallback. Recommended for a LAN NTP server in offline/regtest setups. |
| `NTP_TIMEOUT_MS` | `15000` | Total wait for a successful NTP response before giving up and retrying later. |

| `MAX_UNITS_PER_SUBMIT` | `1000` | Upper bound of units accumulated between submissions. |
| `MIN_BANDWIDTH_SAMPLE_MS` | `5` | Samples shorter than this are ignored as timer noise. |

The ESP32/ESP8266 SNTP client tries up to three servers in order. `pool.ntp.org` is no longer the default because some networks block it. Alternatives: `time.google.com`, `time.cloudflare.com`, `id.pool.ntp.org`, or the IP of a local NTP server (e.g. your router). Time is always interpreted as UTC.

## Bandwidth measurement

Two mechanisms provide throughput numbers. Both are local, application-layer observations, not attested evidence.

### 1. Automatic estimates (always on, no endpoint needed)

- **Download** is measured on each probe: bytes received from `GET /api/poi/info` divided by the request time (kbps).
- **Upload** is measured on each accepted `POST /api/poi/submit`: payload bytes divided by the transfer time (kbps). Because the payload must be built first, the upload value in one report comes from the previous accepted submission.
- Averages are included as `download_kbps` and `upload_kbps` in the report `meta` and in the report fingerprint.
- `PROBE_PATH` can point to another lightweight endpoint if the pool provides one.

### 2. Real speed test (optional endpoint)

| Constant | Default | Description |
|---|---|---|
| `BANDWIDTH_TEST_PATH` | `"/api/poi/bandwidth"` | Path on the same `POOL_DOMAIN` host. `GET ?bytes=N` downloads, `POST` uploads. Set `""` to disable. |
| `BANDWIDTH_TEST_BYTES` | `2048` | Payload size in bytes for both directions. |
| `BANDWIDTH_TEST_INTERVAL_MS` | `60000` | How often the speed test runs. |
| `BANDWIDTH_LIMIT_KBPS` | `0` | `0` = unlimited. Otherwise every HTTP transfer is paced to this ceiling (kbps). |

- The sketch sends `GET /api/poi/bandwidth?bytes=2048` and measures received bytes over elapsed time, then `POST /api/poi/bandwidth` with a known-size padded JSON body and measures sent bytes over elapsed time.
- Results are printed live on Serial: `[bw] speed: down=... kbps, up=... kbps, payload=... bytes`.
- When both directions succeed, these measured values replace the automatic estimates in the next `submit` report (`meta.download_kbps`, `meta.upload_kbps`, and the report fingerprint).
- If the endpoint returns `404` or `501`, the sketch logs `[bw] endpoint unavailable; using informational estimates` and stops retrying; the automatic estimates continue. `BANDWIDTH_TEST_PATH = ""` disables the feature entirely.
- Improving the endpoint is a pool-side task: it should echo at least `bytes` bytes on GET and accept the POST body. It does not need to score the result.
- `BANDWIDTH_LIMIT_KBPS` applies to every regular HTTP request too (register, probe, submit, status, offline), pacing total transferred bytes to the configured ceiling. Pacing is disabled while measuring speed so the reported number is the raw transfer rate.

These values are informational only: PhantomX credits bandwidth from pool-observed, verifier-attested samples, not self-reported values. `/api/poi/bandwidth` is an informational convenience endpoint, not the authoritative PoI Power path.

### 3. Pool-observed verified sampling (gateway/browser only)

The router/NAS gateway and browser dashboard run the real `/api/speedtest/*` challenge chain after an accepted submit. The pool counts transferred bytes and computes throughput; Core attests the accepted result. This is the only path that may feed verified `PoI Power`.

| Setting | Value |
|---|---|
| `POOL_SPEEDTEST_ENABLED` | `true` |
| `POOL_SPEEDTEST_INTERVAL_MS` | `150000` ms; must stay below the `180000` ms sample TTL |
| Phase pacing | 1.2 s observation windows with 64 × 1 MiB uploads |
| Source of truth | Pool-counted bytes from `/api/speedtest/*`, not client-reported Mbps |

`Current Effort` must come only from finalized pool blocks. Do not derive it from local estimates, pending shares, or an unfinalized candidate.

`PROBE_PATH` selects the endpoint used for repeated network probes. Empty means `API_INFO` (`/api/poi/info`) on the same pool host. Use a custom path only if the pool exposes a lightweight endpoint for this purpose.

How units are computed: for each successful probe, the sketch adds one unit plus `min(response_bytes / 1024, 10)`. Units are capped at `MAX_UNITS_PER_SUBMIT` and reset only after the pool accepts the submission. This is a local activity counter, not a score and not evidence.

## Status LED

| Constant | Description |
|---|---|
| `STATUS_LED_PIN = -1` | Auto: use `LED_BUILTIN` from the selected board package. |
| `STATUS_LED_PIN = N` | Override with GPIO `N`. |
| `STATUS_LED_ACTIVE_LOW = true` | LED lights when the pin is LOW (most ESP32/LOLIN boards). Set `false` for active-high LEDs. |

## API paths

These match the PhantomX pool protocol v2 and normally should not be changed:

| Constant | Path |
|---|---|
| `API_REGISTER` | `/api/poi/register` |
| `API_SUBMIT` | `/api/poi/submit` |
| `API_OFFLINE` | `/api/poi/offline` |
| `API_WORKER` | `/api/poi/worker` |
| `API_INFO` | `/api/poi/info` |

## Minimal working example

```cpp
static const char* WIFI_SSID       = "HomeNetwork";
static const char* WIFI_PASSWORD   = "<wifi-password>";
static const char* POOL_DOMAIN     = "127.0.0.1:3000";
static const char* WORKER_NAME     = "esp-miner-01";
static const char* PAYMENT_ADDRESS = "phx1YOUR_REAL_BECH32M_ADDRESS";
```

Never commit real credentials. Keep placeholder values in git and replace them locally.
