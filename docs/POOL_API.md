# Pool API and Evidence Semantics

This sketch uses the token-free PhantomX pool worker API, protocol version 2, as described in [`docs/POOL_PROTOCOL.md`](../../Phantomx/docs/POOL_PROTOCOL.md) in the separate PhantomX core repository.

## Endpoints used

| Sketch action | Method | Path | Purpose |
|---|---|---|---|
| `registerWorker()` | POST | `/api/poi/register` | Register/update the worker for the current epoch |
| `probeNetwork()` | GET | `/api/poi/info` (or `PROBE_PATH`) | Repeated reachability and latency probe |
| `submitWork()` | POST | `/api/poi/submit` | Submit accumulated local work units |
| `refreshStatus()` | GET | `/api/poi/worker?worker_id=...` | Read units and reward accounting |
| `markOffline()` | POST | `/api/poi/offline` | Helper available in the sketch; not sent automatically |
| `runBandwidthTest()` | GET + POST | `/api/poi/bandwidth` (or `BANDWIDTH_TEST_PATH`) | Optional real throughput test on the same host |

All connection details come from the single `POOL_DOMAIN` setting, which canonicalizes to lowercase `host:port` and also becomes the `pool_domain` field below. Example: `127.0.0.1:3000` uses HTTP on loopback; `pool.example.com` uses HTTPS on port 443. API paths are fixed under `/api/poi/`.

## Registration payload

```json
{
  "protocol_version": 2,
  "pool_domain": "127.0.0.1:3000",
  "worker_id": "127.0.0.1:3000/phx1YOUR_BECH32M_ADDRESS.esp-miner-01",
  "operator_id": "phantomx-miner",
  "role": "poi_worker",
  "worker_name": "esp-miner-01",
  "address": "phx1YOUR_BECH32M_ADDRESS",
  "capacity_bytes": "1 MiB",
  "declared_mbps": 100,
  "declared_capacity": "esp32-wifi-worker",
  "client": "phantomx-esp-miner/1.0",
  "board": "ESP32-C3"
}
```

No token or signing key is sent. The worker path is intentionally token-free; abuse control belongs to the pool (rate limits, challenge freshness, duplicate checks) and final trust comes from verifier attestation. The running MiningPool requires `worker_id`, `operator_id`, and `role` on registration; the clients send them before the response is parsed.

The response should contain a `worker_id`. If it does not, the client uses its deterministic local ID in the pool's `pool_domain/address.worker_name` convention. `declared_capacity`, `capacity_bytes`, `declared_mbps`, `client`, and `board` are informational metadata or capacity hints; they are not proof of capacity and do not earn rewards.

## Submission payload

```json
{
  "protocol_version": 2,
  "worker_id": "9f3c...",
  "epoch": 29384122,
  "units": 6,
  "evidence_hash_hex": "<64 hex characters>",
  "meta": {
    "probes": 6,
    "bytes": 1104,
    "rtt_ms": 12,
    "download_kbps": 122,
    "upload_kbps": 0,
    "platform": "ESP32-C3"
  }
}
```

- `epoch` is `unix_time / POOL_EPOCH_SECONDS`. With the current 10-minute cycle, `POOL_EPOCH_SECONDS = 600`. If NTP fails and `REQUIRE_TIME_SYNC = false`, an uptime-based fallback is used; the pool may reject it.
- `units` is a local activity counter: one unit per successful probe plus `min(bytes / 1024, 10)`, capped at `MAX_UNITS_PER_SUBMIT` and reset only after an accepted submission.
- `evidence_hash_hex` is a fingerprint of the report (`worker_id`, epoch, units, probe stats, bandwidth averages, and a nonce), prefixed with `PHX/poi/worker-report/v1`. It uses SHA-256 when mbedtls is available and a labeled non-crypto fallback otherwise.
- `meta` contains optional measurements for pool-side diagnostics. The pool must not treat it as attested evidence.

## Bandwidth fields

| Field | How it is measured |
|---|---|
| `download_kbps` | If the optional speed test succeeded: `bytes_received * 8 / elapsed_ms` from `GET /api/poi/bandwidth?bytes=N`. Otherwise, the average of the same calculation over successful `GET /api/poi/info` probes since the last accepted submission. |
| `upload_kbps` | If the optional speed test succeeded: `payload_bytes * 8 / elapsed_ms` from `POST /api/poi/bandwidth` with a known-size padded JSON body. Otherwise, the average from accepted `POST /api/poi/submit` transfers. The estimate in a report comes from the previous accepted submission because the current payload must be serialized before it can be timed. |

### Optional speed-test endpoint

`runBandwidthTest()` runs every `BANDWIDTH_TEST_INTERVAL_MS` on the same `POOL_DOMAIN` host:

1. `GET /api/poi/bandwidth?bytes=2048` — the endpoint should return at least that many bytes in the response body. The sketch measures the body length over elapsed time.
2. `POST /api/poi/bandwidth` — the sketch sends a JSON body padded to a known size and measures sent bytes over elapsed time.

Results appear on Serial as `[bw] speed: down=... kbps, up=... kbps, payload=... bytes`. When both directions succeed, those values are used in the next submission's `meta` and report fingerprint instead of the automatic estimates. A `404` or `501` response disables further attempts and the sketch falls back to the automatic estimates. Empty `BANDWIDTH_TEST_PATH` disables the feature. The endpoint is a convenience for local testing; it does not need to score or attest the result.

The current MiningPool repository advertises a separate pool-observed speed test under `/api/speedtest/*` (session, garbage, empty, ping, finish). It does not implement `/api/poi/bandwidth`, so the ESP sketch and terminal client receive `404`, disable that convenience test, and keep their informational estimates. The router/NAS gateway and browser dashboard implement the full `/api/speedtest/*` challenge chain after an accepted submit: they download pool-generated random chunks, prove receipt with SHA-256, upload a fixed payload, echo pool ping tokens, and finish against the accepted evidence hash. Pool-counted bytes and pool-measured intervals, not client-reported values, are authoritative for `PoI Power`. This is separate from the ESP/terminal `/api/poi/bandwidth` convenience path, which those clients receive as `404` on the current pool.

Samples shorter than `MIN_BANDWIDTH_SAMPLE_MS` (5 ms) are discarded. `BANDWIDTH_LIMIT_KBPS` (when non-zero) paces regular HTTP transfers to that ceiling, but pacing is disabled while measuring so results reflect the raw transfer rate. The ESP32/terminal estimates and `/api/poi/bandwidth` results are informational application-layer observations. The gateway/browser `/api/speedtest/*` chain is the authoritative source for PoI Power; it is a pool-observed, Core-attested measurement, not a client-reported score.

## What is NOT provided

PhantomX consensus requires verifier-attested evidence:

- Evidence must be tied to a verifier-issued challenge nonce with an expiry.
- Upload/download and latency must be measured by independent verifiers, not self-reported.
- The evidence hash signed by verifiers is `SHA-256d("PHX/poi/evidence/v1" || serialized_evidence)`.
- Independent verification requires valid signatures from distinct verifier keys.
- Reused nonces and stale evidence are rejected.

The sketch does **not** implement any of these verifier-side rules. It cannot sign evidence, prove bandwidth, or attest its own measurements. Therefore:

- Rewards are not guaranteed. The pool may ignore, score, or reject these reports.
- `units` and `meta` are not score components in consensus.
- A pool that credits self-reported units without verifier attestation is operating outside the documented PhantomX model.

This separation is deliberate: it keeps the peripheral client small without weakening the blockchain's proof rules.

## Status response fields read by the sketch

The sketch parses these numeric fields from `GET /api/poi/worker`:

| Field | Meaning |
|---|---|
| `share_units` | Accumulated accepted units for the worker |
| `estimated_reward_atoms` | Estimated reward in atoms (8 decimals for PHX) |
| `paid_atoms` | Atoms already paid out |

Missing fields are silently treated as zero. The serial log prints all three every `STATUS_INTERVAL_MS`.

## Error handling

| HTTP status | Sketch behavior |
|---|---|
| 2xx | Submission accepted; pending units are cleared |
| 401 / 404 / 409 | Worker is no longer accepted; `registered` is cleared to force re-registration |
| Other / network failure | Units are kept and retried on the next interval |
| Connection failure | Logged as HTTP 0; Wi-Fi and registration states are rechecked in `loop()` |

## Offline helper

`markOffline()` builds a `POST /api/poi/offline` body with `protocol_version` and `worker_id`. It is intentionally not called automatically: a sudden reset or power loss cannot be reported reliably. Call it from your own code if you add a controlled shutdown path.
