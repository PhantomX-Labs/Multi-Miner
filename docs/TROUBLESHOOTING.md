# Troubleshooting

## No serial output after upload

- Set the Serial Monitor to **115200 baud**.
- Press the board reset button after opening the monitor.
- On native-USB ESP32-C3/S3 boards, enable **USB CDC On Boot** and re-upload.
- Try a different USB cable: some cables are power-only.

## `wifi connection failed`

- Confirm the SSID is 2.4 GHz; these boards cannot use 5 GHz-only networks.
- Check spelling and case of `WIFI_SSID` / `WIFI_PASSWORD`.
- Move the board closer to the router; check `[wifi] ... RSSI` in the log (below -80 dBm is weak).
- If using the fallback network, verify `WIFI_SSID_2` and `WIFI_PASSWORD_2` are both filled in.
- Increase `WIFI_CONNECT_TIMEOUT_MS` for slow or crowded networks.

## `NTP sync failed` / `pool.ntp.org` is blocked

`pool.ntp.org` is a public time-server pool, not an account or a website you need to register. The website being unavailable does not necessarily mean the NTP service is down, but the DNS name or UDP port 123 can still be blocked by an ISP, firewall, or captive portal. The sketch now uses `time.google.com` first and `time.cloudflare.com` as a fallback.

- Read the startup line `[time] syncing UTC via NTP: ... (+N fallback)` to see which servers are configured.
- Check DNS and UDP 123 from a computer on the same network:
  - Linux/macOS: `nslookup time.google.com` then `ntpdate -q time.google.com`
  - Windows: `w32tm /stripchart /computer:time.google.com /samples:5 /dataonly`
- Try another provider in `NTP_SERVER` / `NTP_SERVER_2`: `time.google.com`, `time.cloudflare.com`, `id.pool.ntp.org`, `0.pool.ntp.org`.
- Best fix for an offline/local pool: run NTP on the LAN (router, chrony, systemd-timesyncd) and set `NTP_SERVER_3` (or `NTP_SERVER`) to that IP, e.g. `"192.168.1.1"`.
- Increase `NTP_TIMEOUT_MS` to `30000` on slow links. The sketch retries automatically every 60 seconds.
- For local/regtest only, set `REQUIRE_TIME_SYNC = false`. The sketch then uses an uptime-based epoch, which may be rejected by the pool.
- TLS with certificate verification also needs a working clock; fix NTP before enabling it.

## `register HTTP 0`

- HTTP 0 means the TCP connection failed, not a pool response.
- Check the single `POOL_DOMAIN` value, e.g. `127.0.0.1:3000` or `https://pool.example.com`. The startup banner prints the parsed `host:port` and scheme.
- Ping the pool host from a computer on the same Wi-Fi network.
- Check firewall rules on the pool machine.
- A path inside `POOL_DOMAIN` is ignored; API paths are always `/api/poi/...`.

## `register HTTP 4xx`

- `400`: invalid JSON or missing fields. Verify the pool accepts protocol version 2 and the fields in [POOL_API.md](POOL_API.md).
- `401`/`403`: the pool requires authentication. Worker endpoints are token-free by design; check the pool configuration.
- `404`: the pool does not expose the v2 `/api/poi/...` paths at the configured host and port.
- `409`: duplicate worker. Change `WORKER_NAME` or clear the pool's stale worker record.

## `submit HTTP 401 / 404 / 409`

The sketch marks the worker as unregistered and re-registers automatically. If it repeats forever, check `POOL_DOMAIN`, `WORKER_NAME`, and the pool's epoch configuration.

## `skipping submit: clock not synced`

`REQUIRE_TIME_SYNC = true` blocks submissions without NTP. Fix time sync, or set it to `false` for local testing only.

## `no units to submit yet`

The sketch submits only after at least one successful probe. Check the `[poi] probe ...` lines. If probes fail, the pool path may be wrong or the pool may be overloaded.

## `down=0 kbps` or `up=0 kbps`

- Samples faster than `MIN_BANDWIDTH_SAMPLE_MS` (5 ms) are ignored because the timing is too noisy.
- `upload_kbps` is 0 in the first report by design; it appears after the first accepted submission (or after the first successful speed test).
- Small payloads over a fast LAN can produce a 0 value if the whole request finishes below 5 ms. Lower `MIN_BANDWIDTH_SAMPLE_MS` to 1 for experiments, but treat the result as approximate.
- Increase `BANDWIDTH_TEST_BYTES` (e.g. `8192`) to lengthen the transfer and get a more stable speed reading.
- Bandwidth values are informational only; they are not attested proof and do not guarantee rewards.

## `[bw] endpoint unavailable; using informational estimates`

- The optional speed-test path (`BANDWIDTH_TEST_PATH`, default `/api/poi/bandwidth`) returned `404` or `501`. The sketch stops retrying it and keeps using the automatic estimates from probes and submissions.
- Implement that endpoint on the pool to get real speed numbers: GET should return at least `bytes` bytes (e.g. `?bytes=2048`), POST should accept the padded JSON body. The response body itself is not parsed.
- Set `BANDWIDTH_TEST_PATH = ""` if you do not want the feature at all.
- If the endpoint exists but returns another error (e.g. `400` or `500`), the log shows `[bw] speed test failed: GET ... POST ...`; check the pool implementation or path.
- Transfer pacing from `BANDWIDTH_LIMIT_KBPS` is disabled during the measurement, so a very low reported speed is the real transfer rate, not an artifact of the limiter.

## Dashboard shows `PoI Power: Not Available`

This is expected until the pool has a fresh, verified pool-observed measurement.
Client-reported Mbps and `/api/poi/bandwidth` estimates are informational and
cannot satisfy it.

- The gateway and direct browser worker run the real `/api/speedtest/*` chain
  after the first accepted submit, then every 150 seconds (2.5 minutes) so it
  stays inside Core's 180-second measurement TTL. Check for
  `[speed] pool-observed: ... attestation=accepted` in the gateway log or
  `pool-observed: ... attestation=accepted` in the browser console.
- A measurement needs an accepted PoI submit first; no submit means no evidence
  hash to bind the measurement to.
- If the pool reports `Measurement did not transfer enough data in a valid
  interval`, the probe finished faster than the pool's 50 ms observation
  minimum. The gateway paces both phases over about 1.2 seconds; do not remove
  that pacing or replace the pool-counted bytes with a local benchmark.
- If `startpoi` fails with `ip_already_bound_to_other_address`, only one owner
  address may use one source IP. Stop the older worker or run all workers on
  that IP with the same owner address; several machines may share one wallet.
- Local/regtest pools must set `speedtest.allow_private_clients: true`. Public
  pools should reject loopback/private probes so a local benchmark is never
  presented as a public connection.
- Core-verified samples expire after 180 seconds. The gateway and browser worker
  refresh every 150 seconds (2.5 minutes) with paced 1.2-second phases and
  64 × 1 MiB uploads, staying inside that TTL.
- The pool must have the Core measurement attestation callback configured;
  otherwise `attestation_status` stays `not_available`.

## `Current Effort: Not Available` / `since block N/A`

Effort is calculated only from finalized pool blocks recorded with a timestamp.

- Fresh regtest harnesses may have no block yet. The local verification setup
  must produce an attested block with a live pool session and two verifier
  attestations before effort can appear.
- Pool configuration with `rpc.disable_block_generation=true`,
  `bft.block_creation_enabled=false`, or `verification.finalize_blocks=false`
  intentionally keeps the chain at genesis; effort stays unavailable by design.
- Once a finalized block is recorded, the dashboard shows elapsed time and
  percentage against the 60-second target. A second block adds the last round
  time and percentage.

## `estimated_atoms=0` and no rewards

Expected in local tests. Local reports are not attested PoI evidence, so no reward is guaranteed. See [POOL_API.md](POOL_API.md) for the evidence rules and the PhantomX core repository documentation for reward cycles.

## TLS handshake failures / `[tls] no automatic CA bundle`

- Use `https://` in `POOL_DOMAIN` (or a non-loopback host without a scheme) to enable TLS. The pool must serve HTTPS on that port.
- Default `POOL_TLS_VERIFY = true` uses automatic verification. Recent Arduino-ESP32 cores log `[tls] using built-in CA bundle (automatic)`; older cores and ESP8266 log `[tls] no automatic CA bundle; accepting any certificate`.
- Set `POOL_TLS_VERIFY = false` to accept any certificate. This works with self-signed or private-CA pools but is for local/testing only.
- Upgrade to a recent Arduino-ESP32 core (3.3.x or newer) to get the built-in bundle. No PEM or extra certificate file is needed for public CAs such as Let's Encrypt.
- Make sure NTP sync succeeded: certificate verification depends on a correct clock.
- Fetch the chain with `openssl s_client -showcerts -connect POOL_DOMAIN_HERE` only to diagnose a certificate problem; there is nothing to paste into the sketch.
- ESP8266 requires core 3.x or newer for `setInsecure()`.

## Random reboots

- Weak power supply or USB port: use a stable 5 V source rated for at least 500 mA.
- TLS handshakes and Wi-Fi association draw peak current; brownouts usually happen there.
- Reduce `HTTP_MAX_BODY` if heap is tight on an ESP8266 with other libraries added.

## LED never blinks

- Check `STATUS_LED_PIN` and `STATUS_LED_ACTIVE_LOW` against your board schematic.
- Some S3 boards use an addressable RGB LED that cannot be driven by `digitalWrite()`; set `STATUS_LED_PIN` to a regular GPIO or leave it at `-1` only if the core maps `LED_BUILTIN` correctly.

## Compile errors

- Confirm the correct core is installed (ESP32 or ESP8266).
- Guard message `This sketch only supports Arduino-ESP32 and Arduino-ESP8266 boards.` means the selected board uses another core.
- `setInsecure() is not a member of ...` on ESP8266 means the core is older than 3.x; upgrade it.
- Remove any conflicting global `WiFiClient` variable names if you merge this sketch into a larger project.
