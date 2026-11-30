/*
 * PhantomX ESP32/ESP8266 PoI Worker
 * ---------------------------------
 * A small Arduino sketch that connects an ESP board to a PhantomX MiningPool
 * over Wi-Fi and reports local network contribution as a PoI worker.
 *
 * IMPORTANT: This sketch reports WORK, it does not create consensus-valid
 * proof. PhantomX PoI evidence must be measured and attested by independent
 * verifiers. Self-reported values from this device are accounting hints only;
 * see docs/POOL_API.md before using this on a public pool.
 *
 * Supported cores: Arduino-ESP32 (ESP32, C3, S3, C6, H2, LOLIN32, ...) and
 * Arduino-ESP8266 (LOLIN/Wemos D1 mini, NodeMCU, ...).
 *
 * All user settings are in the CONFIGURATION block below.
 */

#include <Arduino.h>
#include <time.h>

#if defined(ARDUINO_ARCH_ESP32)
#include <WiFi.h>
#include <WiFiClientSecure.h>
#define PHX_PLATFORM "ESP32"
#elif defined(ARDUINO_ARCH_ESP8266)
#include <ESP8266WiFi.h>
#include <WiFiClientSecure.h>
#define PHX_PLATFORM "ESP8266"
#else
#error "This sketch only supports Arduino-ESP32 and Arduino-ESP8266 boards."
#endif

#if __has_include(<mbedtls/md.h>)
#include <mbedtls/md.h>
#define PHX_HAS_MBEDTLS 1
#endif

// ===========================================================================
// CONFIGURATION - edit these values before flashing
// ===========================================================================

// ---- Wi-Fi (required) ------------------------------------------------------
static const char* WIFI_SSID      = "YOUR_WIFI_SSID";
static const char* WIFI_PASSWORD  = "YOUR_WIFI_PASSWORD";
// Optional second network, leave empty to disable.
static const char* WIFI_SSID_2    = "";
static const char* WIFI_PASSWORD_2 = "";

// ---- PhantomX pool (required) ---------------------------------------------
// The ONLY pool setting: host and optional port, e.g. "127.0.0.1:3000" or
// "pool.example.com:443". An optional scheme is accepted: "http://host:port"
// or "https://host:port". Without a scheme, loopback uses HTTP on port 3000
// and any other host uses HTTPS on port 443, matching the PhantomX Qt/CLI
// miner convention. The value is canonicalized to lowercase "host:port"
// before it is sent as "pool_domain" in the v2 registration payload.
static const char* POOL_DOMAIN    = "127.0.0.1:3000";
// TLS certificate handling (pool identity still comes from POOL_DOMAIN only).
// false = accept any certificate (simple, for local/regtest use).
// true  = automatic verification with the core's built-in CA bundle (no PEM).
//         If the core has no bundle, the sketch warns and accepts any certificate.
static const bool POOL_TLS_VERIFY = true;

// ---- Worker identity (required) -------------------------------------------
static const char* WORKER_NAME    = "esp-miner-01";
// Your bech32m PHX payout address. Double-check this before flashing.
static const char* PAYMENT_ADDRESS = "phx1REPLACE_WITH_YOUR_BECH32M_ADDRESS";
// Informational capacity tag sent at registration.
static const char* DECLARED_CAPACITY = "esp32-wifi-worker";
// Pool-side worker identity fields. The pool requires worker_id, operator_id
// and role on POST /api/poi/register. WORKER_ID is derived locally as
// "pool_domain/address.worker_name" when the pool does not return one.
static const char* OPERATOR_ID      = "phantomx-miner";
static const char* WORKER_ROLE      = "poi_worker";
static const char* CAPACITY_BYTES   = "1 MiB";
static const uint32_t DECLARED_MBPS = 100;

// ---- Timing and PoI work ---------------------------------------------------
static const unsigned long WIFI_CONNECT_TIMEOUT_MS = 20000;
static const unsigned long RECONNECT_INTERVAL_MS   = 5000;
static const unsigned long PROBE_INTERVAL_MS       = 10000;
static const unsigned long SUBMIT_INTERVAL_MS      = 60000;
static const unsigned long STATUS_INTERVAL_MS      = 60000;
static const unsigned long HTTP_TIMEOUT_MS         = 10000;
// Pool accounting epoch length in seconds (10 minutes in the current design).
static const uint64_t POOL_EPOCH_SECONDS = 600;
// If true, shares are not submitted until the clock is synced with NTP.
static const bool REQUIRE_TIME_SYNC = true;
// Up to three NTP servers are tried in order. Use "" to disable a slot.
// For an offline/local pool, put a LAN NTP server address in NTP_SERVER_3.
static const char* NTP_SERVER   = "time.google.com";
static const char* NTP_SERVER_2 = "time.cloudflare.com";
static const char* NTP_SERVER_3 = "";
static const unsigned long NTP_TIMEOUT_MS = 15000;
// Maximum work units accumulated between two submissions.
static const uint32_t MAX_UNITS_PER_SUBMIT = 1000;
// Ignore throughput samples shorter than this to reduce timer noise (ms).
static const uint16_t MIN_BANDWIDTH_SAMPLE_MS = 5;

// ---- Bandwidth speed test --------------------------------------------------
// Optional endpoint on the same POOL_DOMAIN host. GET = download test,
// POST = upload test. Leave "" to disable and use informational estimates.
static const char* BANDWIDTH_TEST_PATH = "/api/poi/bandwidth";
static const uint32_t BANDWIDTH_TEST_BYTES = 2048;
static const unsigned long BANDWIDTH_TEST_INTERVAL_MS = 60000;
// 0 = unlimited. Otherwise each HTTP transfer is paced to this ceiling (kbps).
static const uint32_t BANDWIDTH_LIMIT_KBPS = 0;

// ---- Status LED ------------------------------------------------------------
// -1 uses the board's LED_BUILTIN. Set a GPIO number to override.
static const int8_t STATUS_LED_PIN = -1;
// Most ESP32/LOLIN boards have an active-low built-in LED. Set false otherwise.
static const bool STATUS_LED_ACTIVE_LOW = true;

// ---- API paths (normally unchanged) ---------------------------------------
static const char* API_REGISTER = "/api/poi/register";
static const char* API_SUBMIT   = "/api/poi/submit";
static const char* API_OFFLINE  = "/api/poi/offline";
static const char* API_WORKER   = "/api/poi/worker";
static const char* API_INFO     = "/api/poi/info";
// Endpoint used as a repeated network probe. Empty uses API_INFO.
static const char* PROBE_PATH   = "";

// ===========================================================================
// END OF CONFIGURATION - you should not need to edit below this line
// ===========================================================================

static const uint16_t HTTP_MAX_BODY = 8192;
static const uint32_t PROTOCOL_VERSION = 2;

struct PoolEndpoint {
  String host;
  String domain;  // canonical lowercase "host:port" sent to the pool
  uint16_t port = 3000;
  bool tls = false;
  bool valid = false;
};

static PoolEndpoint pool;
static String workerId;
static bool timeSynced = false;
static bool registered = false;

static unsigned long lastWifiAttemptMs = 0;
static unsigned long lastTimeAttemptMs = 0;
static unsigned long lastRegisterMs = 0;
static unsigned long lastProbeMs = 0;
static unsigned long lastSubmitMs = 0;
static unsigned long lastStatusMs = 0;

static uint32_t pendingUnits = 0;
static uint32_t probeCount = 0;
static uint32_t probeBytes = 0;
static uint32_t probeRttSum = 0;
static uint32_t downloadKbpsSum = 0;
static uint32_t uploadKbpsSum = 0;
static uint32_t downloadSamples = 0;
static uint32_t uploadSamples = 0;
static uint32_t reportCounter = 0;

static unsigned long lastBandwidthTestMs = 0;
static bool bandwidthTestSupported = true;
static bool bandwidthTestDone = false;
static bool measuredDownloadOk = false;
static bool measuredUploadOk = false;
static uint32_t measuredDownloadKbps = 0;
static uint32_t measuredUploadKbps = 0;

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

static bool isLoopbackHost(const String& host) {
  return host == "localhost" || host == "127.0.0.1" || host == "::1";
}

// Converts the single POOL_DOMAIN setting into host, port and TLS mode.
static PoolEndpoint parsePoolDomain(const char* value) {
  PoolEndpoint ep;
  String raw(value == nullptr ? "" : value);
  raw.trim();
  raw.toLowerCase();

  bool schemeGiven = false;
  if (raw.startsWith("https://")) {
    ep.tls = true;
    raw = raw.substring(8);
    schemeGiven = true;
  } else if (raw.startsWith("http://")) {
    ep.tls = false;
    raw = raw.substring(7);
    schemeGiven = true;
  }

  const int slash = raw.indexOf('/');
  if (slash >= 0) raw = raw.substring(0, slash);

  bool portGiven = false;
  const int colon = raw.indexOf(':');
  if (colon > 0) {
    ep.port = static_cast<uint16_t>(atoi(raw.c_str() + colon + 1));
    raw = raw.substring(0, colon);
    portGiven = ep.port > 0;
  }

  ep.host = raw;
  if (!schemeGiven && !isLoopbackHost(ep.host)) ep.tls = true;
  if (!portGiven) ep.port = isLoopbackHost(ep.host) ? 3000 : (ep.tls ? 443 : 80);
  ep.domain = ep.host + ":" + String(ep.port);
  ep.valid = ep.host.length() > 0 && ep.port > 0;
  return ep;
}

// Application-layer throughput from transferred bytes and elapsed time (kbps).
static uint32_t kbpsFromBytes(uint32_t bytes, uint32_t elapsedMs) {
  if (bytes == 0 || elapsedMs < MIN_BANDWIDTH_SAMPLE_MS) return 0;
  return static_cast<uint32_t>((static_cast<uint64_t>(bytes) * 8ULL) / elapsedMs);
}

// Paces a transfer so its average rate does not exceed BANDWIDTH_LIMIT_KBPS.
static void paceTransfer(uint32_t bytes, uint32_t elapsedMs) {
  volatile uint32_t limit = BANDWIDTH_LIMIT_KBPS;
  if (limit == 0 || bytes == 0) return;
  const uint32_t minimumMs = static_cast<uint32_t>(
      (static_cast<uint64_t>(bytes) * 8ULL) / limit);
  if (minimumMs > elapsedMs) delay(minimumMs - elapsedMs);
}

static String payloadPadding(uint32_t bytes) {
  String out;
  if (bytes == 0) return out;
  out.reserve(bytes);
  for (uint32_t i = 0; i < bytes; ++i) out += static_cast<char>('a' + (i % 26));
  return out;
}

static String chipName() {
#if defined(ARDUINO_ARCH_ESP32)
  return String(ESP.getChipModel());
#else
  char buf[16];
  snprintf(buf, sizeof(buf), "%08X", ESP.getChipId());
  return String(buf);
#endif
}

static int statusLedPin() {
#if defined(LED_BUILTIN)
  return STATUS_LED_PIN < 0 ? LED_BUILTIN : static_cast<int>(STATUS_LED_PIN);
#else
  return STATUS_LED_PIN < 0 ? 2 : static_cast<int>(STATUS_LED_PIN);
#endif
}

static void ledWrite(bool on) {
  const int pin = statusLedPin();
  if (pin < 0) return;
  digitalWrite(pin, STATUS_LED_ACTIVE_LOW ? !on : on);
}

static void blink(unsigned long periodMs) {
  if (periodMs == 0) { ledWrite(false); return; }
  ledWrite((millis() % periodMs) < (periodMs / 2));
}

static String jsonEscape(const char* value) {
  String out;
  if (value == nullptr) return out;
  for (const char* p = value; *p != '\0'; ++p) {
    switch (*p) {
      case '"':  out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n";  break;
      case '\r': out += "\\r";  break;
      case '\t': out += "\\t";  break;
      default:
        if (static_cast<uint8_t>(*p) < 0x20) {
          char buf[8];
          snprintf(buf, sizeof(buf), "\\u%04x", static_cast<uint8_t>(*p));
          out += buf;
        } else {
          out += *p;
        }
    }
  }
  return out;
}

// Minimal top-level JSON reader: enough for pool responses, no library needed.
static bool jsonGetString(const String& json, const char* key, String& out) {
  String needle = String("\"") + key + "\"";
  int pos = json.indexOf(needle);
  if (pos < 0) return false;
  pos = json.indexOf(':', pos + needle.length());
  if (pos < 0) return false;
  ++pos;
  while (pos < json.length() && isspace(static_cast<unsigned char>(json[pos]))) ++pos;
  if (pos >= json.length() || json[pos] != '"') return false;
  ++pos;
  out = "";
  while (pos < json.length()) {
    const char c = json[pos++];
    if (c == '"') return true;
    if (c == '\\' && pos < json.length()) {
      const char e = json[pos++];
      switch (e) {
        case 'n': out += '\n'; break;
        case 'r': out += '\r'; break;
        case 't': out += '\t'; break;
        default:  out += e;    break;
      }
    } else {
      out += c;
    }
  }
  return false;
}

static bool jsonGetNumber(const String& json, const char* key, uint64_t& out) {
  String needle = String("\"") + key + "\"";
  int pos = json.indexOf(needle);
  if (pos < 0) return false;
  pos = json.indexOf(':', pos + needle.length());
  if (pos < 0) return false;
  ++pos;
  while (pos < json.length() && isspace(static_cast<unsigned char>(json[pos]))) ++pos;
  String digits;
  while (pos < json.length() && (isdigit(static_cast<unsigned char>(json[pos])) || json[pos] == '-')) {
    digits += json[pos++];
  }
  if (digits.length() == 0) return false;
  out = static_cast<uint64_t>(atoll(digits.c_str()));
  return true;
}

static String hexEncode(const uint8_t* data, size_t len) {
  static const char* digits = "0123456789abcdef";
  String out;
  out.reserve(len * 2);
  for (size_t i = 0; i < len; ++i) {
    out += digits[data[i] >> 4];
    out += digits[data[i] & 0x0f];
  }
  return out;
}

// SHA-256 when mbedtls is present; otherwise a clearly marked non-crypto
// digest for local/regtest use only. The result is a REPORT FINGERPRINT,
// never consensus-valid PoI evidence.
static String reportFingerprint(const String& text) {
#if defined(PHX_HAS_MBEDTLS)
  uint8_t digest[32] = {0};
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  const mbedtls_md_info_t* info = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
  if (info != nullptr && mbedtls_md_setup(&ctx, info, 0) == 0 &&
      mbedtls_md_starts(&ctx) == 0 &&
      mbedtls_md_update(&ctx, reinterpret_cast<const unsigned char*>(text.c_str()), text.length()) == 0 &&
      mbedtls_md_finish(&ctx, digest) == 0) {
    mbedtls_md_free(&ctx);
    return hexEncode(digest, sizeof(digest));
  }
  mbedtls_md_free(&ctx);
#endif
  uint64_t h1 = 1469598103934665603ULL, h2 = 1099511628211ULL;
  for (size_t i = 0; i < text.length(); ++i) {
    h1 = (h1 ^ static_cast<uint8_t>(text[i])) * 1099511628211ULL;
    h2 = (h2 + static_cast<uint8_t>(text[i]) + i) * 1099511628211ULL;
  }
  String out = "00000000000000000000000000000000";
  out += hexEncode(reinterpret_cast<const uint8_t*>(&h1), sizeof(h1));
  out += hexEncode(reinterpret_cast<const uint8_t*>(&h2), sizeof(h2));
  return out.substring(0, 64);
}

static String localWorkerId() {
  // Matches the pool's advertised worker_id convention:
  // "pool_domain/address.worker_name". Deterministic for the same settings.
  String name = String(WORKER_NAME);
  name.replace('/', '_');
  name.replace(' ', '_');
  String address = String(PAYMENT_ADDRESS);
  address.replace('/', '_');
  address.replace(' ', '_');
  return pool.domain + "/" + address + "." + name;
}

static uint64_t currentEpoch() {
#if defined(ARDUINO_ARCH_ESP32) || defined(ARDUINO_ARCH_ESP8266)
  if (timeSynced) {
    time_t now = time(nullptr);
    return static_cast<uint64_t>(now) / POOL_EPOCH_SECONDS;
  }
#endif
  // Fallback for an unsynced clock: uptime-based epoch. The pool may reject it.
  return (static_cast<uint64_t>(millis()) / 1000ULL) / POOL_EPOCH_SECONDS;
}

// ---------------------------------------------------------------------------
// Wi-Fi, NTP and HTTP transport
// ---------------------------------------------------------------------------

static bool connectWifi(const char* ssid, const char* password, unsigned long timeoutMs) {
  if (ssid == nullptr || ssid[0] == '\0') return false;
  Serial.printf("[wifi] connecting to '%s' ...\n", ssid);
  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid, password);
  const unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < timeoutMs) {
    blink(200);
    delay(100);
    yield();
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("[wifi] connected, IP=%s, RSSI=%d dBm\n",
                  WiFi.localIP().toString().c_str(), WiFi.RSSI());
    return true;
  }
  Serial.println("[wifi] connection failed");
  WiFi.disconnect();
  return false;
}

static bool connectWifi() {
  if (connectWifi(WIFI_SSID, WIFI_PASSWORD, WIFI_CONNECT_TIMEOUT_MS)) return true;
  return connectWifi(WIFI_SSID_2, WIFI_PASSWORD_2, WIFI_CONNECT_TIMEOUT_MS);
}

static void tryTimeSync() {
  lastTimeAttemptMs = millis();
#if defined(ARDUINO_ARCH_ESP32)
  setenv("TZ", "UTC0", 1);
  tzset();
#endif
  const char* s1 = (NTP_SERVER[0] == '\0') ? nullptr : NTP_SERVER;
  const char* s2 = (NTP_SERVER_2[0] == '\0') ? nullptr : NTP_SERVER_2;
  const char* s3 = (NTP_SERVER_3[0] == '\0') ? nullptr : NTP_SERVER_3;
  Serial.printf("[time] syncing UTC via NTP: %s (+%d fallback)\n",
                s1 == nullptr ? "none" : s1, (s2 == nullptr ? 0 : 1) + (s3 == nullptr ? 0 : 1));
  configTime(0, 0, s1, s2, s3);

  struct tm tmInfo;
  const unsigned long start = millis();
  while (millis() - start < NTP_TIMEOUT_MS) {
    if (getLocalTime(&tmInfo, 50) && tmInfo.tm_year > 120) {
      timeSynced = true;
      Serial.println("[time] NTP sync OK (UTC)");
      return;
    }
    delay(250);
    yield();
  }
  timeSynced = false;
  Serial.println("[time] NTP sync failed; check DNS/UDP 123 or use a LAN NTP server");
}

struct HttpResponse {
  int code = 0;
  String body;
};

template <typename ClientT>
static HttpResponse readResponse(ClientT& client) {
  HttpResponse response;
  String line;
  unsigned long lastByteMs = millis();
  bool headersDone = false;

  while ( millis() - lastByteMs < HTTP_TIMEOUT_MS &&
          (client.connected() || client.available() > 0)) {
    while (client.available() > 0) {
      const char c = static_cast<char>(client.read());
      lastByteMs = millis();
      if (!headersDone) {
        line += c;
        if (line.endsWith("\r\n")) {
          if (line == "\r\n") {
            headersDone = true;
          } else if (response.code == 0 && line.startsWith("HTTP/")) {
            int space = line.indexOf(' ');
            if (space > 0) response.code = atoi(line.c_str() + space + 1);
          }
          line = "";
        }
      } else if (response.body.length() < HTTP_MAX_BODY) {
        response.body += c;
      }
    }
    if (!client.available()) delay(1);
  }
  return response;
}

template <typename ClientT>
static HttpResponse sendRequest(ClientT& client, const char* method,
                                const char* path, const String& payload) {
  HttpResponse response;
  if (!client.connected()) return response;

  String request;
  request.reserve(256 + payload.length());
  request += method;
  request += " ";
  request += path;
  request += " HTTP/1.1\r\n";
  request += "Host: ";
  request += pool.domain;
  request += "\r\n";
  request += "User-Agent: phantomx-esp-miner/1.0\r\n";
  request += "Accept: application/json\r\n";
  if (strcmp(method, "POST") == 0) {
    request += "Content-Type: application/json\r\n";
    request += "Content-Length: ";
    request += String(payload.length());
    request += "\r\n";
  }
  request += "Connection: close\r\n\r\n";
  if (strcmp(method, "POST") == 0) request += payload;

  client.print(request);
  client.flush();
  return readResponse(client);
}

// Compile-time detection of NetworkClientSecure::useBuiltinCACertBundle().
// Available in recent Arduino-ESP32 cores; absent on older cores/ESP8266.
template <typename ClientT>
static auto tryBuiltinCaBundle(ClientT& client, int)
    -> decltype(client.useBuiltinCACertBundle(), true) {
  client.useBuiltinCACertBundle();
  return true;
}

template <typename ClientT>
static bool tryBuiltinCaBundle(ClientT&, long) {
  return false;
}

static void applyTlsTrust(WiFiClientSecure& client) {
  if (!POOL_TLS_VERIFY) {
    client.setInsecure();
    return;
  }

  if (tryBuiltinCaBundle(client, 0)) {
    Serial.println("[tls] using built-in CA bundle (automatic)");
    return;
  }

  // No trust anchor available on this core: keep the device usable but be loud.
  Serial.println("[tls] no automatic CA bundle; accepting any certificate");
  client.setInsecure();
}

static HttpResponse apiRequest(const char* method, const char* path,
                               const String& payload = String(),
                               bool applyPacing = true) {
  if (WiFi.status() != WL_CONNECTED) return HttpResponse();

  const unsigned long started = millis();
  HttpResponse response;
  if (pool.tls) {
    WiFiClientSecure client;
    client.setTimeout(HTTP_TIMEOUT_MS);
    applyTlsTrust(client);
    if (!client.connect(pool.host.c_str(), pool.port)) return HttpResponse();
    response = sendRequest(client, method, path, payload);
  } else {
    WiFiClient client;
    client.setTimeout(HTTP_TIMEOUT_MS);
    if (!client.connect(pool.host.c_str(), pool.port)) return HttpResponse();
    response = sendRequest(client, method, path, payload);
  }

  if (applyPacing) {
    paceTransfer(static_cast<uint32_t>(payload.length() + response.body.length()),
                 static_cast<uint32_t>(millis() - started));
  }
  return response;
}

// ---------------------------------------------------------------------------
// Pool operations (protocol v2, token-free worker path)
// ---------------------------------------------------------------------------

static void registerWorker() {
  lastRegisterMs = millis();

  String payload = "{";
  payload += "\"protocol_version\":";
  payload += String(PROTOCOL_VERSION);
  payload += ",\"pool_domain\":\"";  payload += jsonEscape(pool.domain.c_str());  payload += "\"";
  payload += ",\"worker_id\":\"";     payload += jsonEscape(localWorkerId().c_str()); payload += "\"";
  payload += ",\"operator_id\":\"";   payload += jsonEscape(OPERATOR_ID); payload += "\"";
  payload += ",\"role\":\"";          payload += jsonEscape(WORKER_ROLE); payload += "\"";
  payload += ",\"worker_name\":\"";   payload += jsonEscape(WORKER_NAME);   payload += "\"";
  payload += ",\"address\":\"";       payload += jsonEscape(PAYMENT_ADDRESS); payload += "\"";
  payload += ",\"capacity_bytes\":\""; payload += jsonEscape(CAPACITY_BYTES); payload += "\"";
  payload += ",\"declared_mbps\":";   payload += String(DECLARED_MBPS);
  payload += ",\"declared_capacity\":\""; payload += jsonEscape(DECLARED_CAPACITY); payload += "\"";
  payload += ",\"client\":\"phantomx-esp-miner/1.0\"";
  payload += ",\"board\":\""; payload += jsonEscape(chipName().c_str()); payload += "\"";
  payload += "}";

  Serial.println("[pool] registering worker ...");
  const HttpResponse response = apiRequest("POST", API_REGISTER, payload);
  Serial.printf("[pool] register HTTP %d\n", response.code);

  String returnedId;
  if (response.code >= 200 && response.code < 300 &&
      jsonGetString(response.body, "worker_id", returnedId) && returnedId.length() >= 8) {
    workerId = returnedId;
  } else {
    workerId = localWorkerId();
    Serial.println("[pool] no worker_id returned; using deterministic local id");
  }

  registered = (response.code >= 200 && response.code < 300);
  if (registered) {
    lastProbeMs = millis();
    lastSubmitMs = millis();
    lastStatusMs = millis();
    Serial.printf("[pool] worker_id=%s\n", workerId.c_str());
  } else if (response.body.length() > 0) {
    Serial.printf("[pool] response: %s\n", response.body.c_str());
  }
}

static void markOffline() {
  if (workerId.length() == 0) return;
  const String payload = String("{\"protocol_version\":") + PROTOCOL_VERSION +
                         ",\"worker_id\":\"" + jsonEscape(workerId.c_str()) + "\"}";
  const HttpResponse response = apiRequest("POST", API_OFFLINE, payload);
  Serial.printf("[pool] offline HTTP %d\n", response.code);
}

// Real throughput test: GET/POST a known payload size on the same pool host.
// Pacing is disabled while measuring and applied afterwards, so the reported
// speed is the raw transfer rate.
static void runBandwidthTest() {
  lastBandwidthTestMs = millis();
  if (BANDWIDTH_TEST_PATH[0] == '\0') {
    Serial.println("[bw] speed test disabled (BANDWIDTH_TEST_PATH is empty)");
    return;
  }
  if (!bandwidthTestSupported) return;

  const String downloadPath = String(BANDWIDTH_TEST_PATH) + "?bytes=" +
                              String(BANDWIDTH_TEST_BYTES);
  const unsigned long dlStart = millis();
  const HttpResponse dl = apiRequest("GET", downloadPath.c_str(), String(), false);
  const uint32_t dlElapsed = static_cast<uint32_t>(millis() - dlStart);
  const uint32_t dlSpeed = kbpsFromBytes(dl.body.length(), dlElapsed);
  paceTransfer(dl.body.length(), dlElapsed);

  String uploadPayload = "{";
  uploadPayload += "\"protocol_version\":";
  uploadPayload += String(PROTOCOL_VERSION);
  uploadPayload += ",\"worker_id\":\"";
  uploadPayload += jsonEscape(workerId.c_str());
  uploadPayload += "\",\"direction\":\"upload\",\"payload\":\"";
  uploadPayload += payloadPadding(BANDWIDTH_TEST_BYTES);
  uploadPayload += "\"}";
  const unsigned long ulStart = millis();
  const HttpResponse ul = apiRequest("POST", BANDWIDTH_TEST_PATH, uploadPayload, false);
  const uint32_t ulElapsed = static_cast<uint32_t>(millis() - ulStart);
  const uint32_t ulSpeed = kbpsFromBytes(uploadPayload.length(), ulElapsed);
  paceTransfer(uploadPayload.length(), ulElapsed);

  const bool dlOk = dl.code >= 200 && dl.code < 300;
  const bool ulOk = ul.code >= 200 && ul.code < 300;
  const bool missing = dl.code == 404 || ul.code == 404 || dl.code == 501 || ul.code == 501;
  if (missing && !dlOk && !ulOk) {
    bandwidthTestSupported = false;
    Serial.println("[bw] endpoint unavailable; using informational estimates");
    return;
  }

  if (dlOk) {
    measuredDownloadKbps = dlSpeed;
    measuredDownloadOk = true;
  }
  if (ulOk) {
    measuredUploadKbps = ulSpeed;
    measuredUploadOk = true;
  }
  if (dlOk || ulOk) {
    bandwidthTestDone = true;
    Serial.printf("[bw] speed: down=%u kbps, up=%u kbps, payload=%u bytes\n",
                  measuredDownloadKbps, measuredUploadKbps, BANDWIDTH_TEST_BYTES);
  } else {
    Serial.printf("[bw] speed test failed: GET %d POST %d\n", dl.code, ul.code);
  }
}

static void probeNetwork() {
  lastProbeMs = millis();
  const char* path = (PROBE_PATH[0] == '\0') ? API_INFO : PROBE_PATH;
  const unsigned long start = millis();
  const HttpResponse response = apiRequest("GET", path);
  const uint32_t rtt = static_cast<uint32_t>(millis() - start);

  if (response.code >= 200 && response.code < 300) {
    ++probeCount;
    probeBytes += response.body.length();
    probeRttSum += rtt;

    // Download bandwidth: bytes actually received divided by probe time.
    const uint32_t downKbps = kbpsFromBytes(response.body.length(), rtt);
    downloadKbpsSum += downKbps;
    ++downloadSamples;

    // One unit per completed probe plus a small bounded bytes-based component.
    const uint32_t units = 1 + (response.body.length() / 1024 > 10 ? 10 : response.body.length() / 1024);
    if (pendingUnits <= MAX_UNITS_PER_SUBMIT - units) {
      pendingUnits += units;
    } else {
      pendingUnits = MAX_UNITS_PER_SUBMIT;
    }
    Serial.printf("[poi] probe OK rtt=%lums bytes=%d down=%u kbps units=%u\n",
                  static_cast<unsigned long>(rtt), response.body.length(), downKbps, pendingUnits);
  } else {
    Serial.printf("[poi] probe failed HTTP %d\n", response.code);
  }
}

static void submitWork() {
  lastSubmitMs = millis();
  if (pendingUnits == 0) {
    Serial.println("[poi] no units to submit yet");
    return;
  }

  const uint64_t epoch = currentEpoch();
  if (!timeSynced && REQUIRE_TIME_SYNC) {
    Serial.println("[poi] skipping submit: clock not synced");
    return;
  }

  const uint32_t avgRtt = probeCount == 0 ? 0 : probeRttSum / probeCount;
  const uint32_t avgDownloadKbps = downloadSamples == 0 ? 0 : downloadKbpsSum / downloadSamples;
  // Upload samples come from previously accepted submissions: the current POST
  // payload has to be built before its transfer can be timed.
  const uint32_t avgUploadKbps = uploadSamples == 0 ? 0 : uploadKbpsSum / uploadSamples;
  // Prefer the real throughput test per direction when it succeeded there.
  const uint32_t reportDownKbps = measuredDownloadOk ? measuredDownloadKbps : avgDownloadKbps;
  const uint32_t reportUpKbps = measuredUploadOk ? measuredUploadKbps : avgUploadKbps;
  ++reportCounter;
  const String nonce = String(millis()) + "." + String(micros()) + "." + String(reportCounter);
  const String digestInput = String("PHX/poi/worker-report/v1|") + workerId + "|" +
                             String(static_cast<unsigned long long>(epoch)) + "|" +
                             String(pendingUnits) + "|" + String(probeCount) + "|" +
                             String(probeBytes) + "|" + String(avgRtt) + "|" +
                             String(reportDownKbps) + "|" + String(reportUpKbps) + "|" + nonce;
  const String evidenceHash = reportFingerprint(digestInput);

  String payload = "{";
  payload += "\"protocol_version\":";
  payload += String(PROTOCOL_VERSION);
  payload += ",\"worker_id\":\"";        payload += jsonEscape(workerId.c_str()); payload += "\"";
  payload += ",\"epoch\":";              payload += String(static_cast<unsigned long long>(epoch));
  payload += ",\"units\":";              payload += String(pendingUnits);
  payload += ",\"evidence_hash_hex\":\""; payload += evidenceHash; payload += "\"";
  payload += ",\"meta\":{";
  payload += "\"probes\":";        payload += String(probeCount);
  payload += ",\"bytes\":";        payload += String(probeBytes);
  payload += ",\"rtt_ms\":";       payload += String(avgRtt);
  payload += ",\"download_kbps\":"; payload += String(reportDownKbps);
  payload += ",\"upload_kbps\":";   payload += String(reportUpKbps);
  payload += ",\"platform\":\"";    payload += PHX_PLATFORM; payload += "\"";
  payload += "}}";

  Serial.printf("[poi] submitting epoch=%llu units=%u down=%u kbps up=%u kbps (%s)\n",
                static_cast<unsigned long long>(epoch), pendingUnits,
                reportDownKbps, reportUpKbps,
                bandwidthTestDone ? "speed test" : "estimates");
  const unsigned long uploadStartMs = millis();
  const HttpResponse response = apiRequest("POST", API_SUBMIT, payload);
  const uint32_t uploadElapsedMs = static_cast<uint32_t>(millis() - uploadStartMs);
  Serial.printf("[poi] submit HTTP %d\n", response.code);

  if (response.code >= 200 && response.code < 300) {
    // Upload bandwidth: bytes sent in the accepted POST divided by its time.
    const uint32_t upKbps = kbpsFromBytes(payload.length(), uploadElapsedMs);
    pendingUnits = 0;
    probeCount = 0;
    probeBytes = 0;
    probeRttSum = 0;
    downloadKbpsSum = 0;
    downloadSamples = 0;
    uploadKbpsSum = upKbps;
    uploadSamples = upKbps > 0 ? 1 : 0;
  } else if (response.code == 401 || response.code == 404 || response.code == 409) {
    Serial.println("[pool] worker no longer accepted; re-registering");
    registered = false;
  }
  if (response.body.length() > 0) {
    Serial.printf("[poi] response: %s\n", response.body.c_str());
  }
}

static void refreshStatus() {
  lastStatusMs = millis();
  const String path = String(API_WORKER) + "?worker_id=" + jsonEscape(workerId.c_str());
  const HttpResponse response = apiRequest("GET", path.c_str());
  if (response.code != 200) {
    Serial.printf("[pool] status HTTP %d\n", response.code);
    return;
  }
  uint64_t units = 0, estimated = 0, paid = 0;
  jsonGetNumber(response.body, "share_units", units);
  jsonGetNumber(response.body, "estimated_reward_atoms", estimated);
  jsonGetNumber(response.body, "paid_atoms", paid);
  Serial.printf("[pool] status: units=%llu estimated_atoms=%llu paid_atoms=%llu\n",
                static_cast<unsigned long long>(units),
                static_cast<unsigned long long>(estimated),
                static_cast<unsigned long long>(paid));
}

static void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  registered = false;
  blink(150);
  if (millis() - lastWifiAttemptMs < RECONNECT_INTERVAL_MS) return;
  lastWifiAttemptMs = millis();
  Serial.println("[wifi] link lost, reconnecting ...");
  if (connectWifi()) {
    lastProbeMs = millis();
    lastBandwidthTestMs = millis();
    lastSubmitMs = millis();
    lastStatusMs = millis();
    lastRegisterMs = millis();
    lastTimeAttemptMs = millis();
    timeSynced = false;
  }
}

// ---------------------------------------------------------------------------
// Arduino entry points
// ---------------------------------------------------------------------------

void setup() {
  Serial.begin(115200);
  delay(200);
  pinMode(statusLedPin(), OUTPUT);
  ledWrite(false);

  pool = parsePoolDomain(POOL_DOMAIN);

  Serial.println();
  Serial.println("===================================================");
  Serial.println(" PhantomX ESP PoI Miner");
  Serial.printf(" Platform: %s | Chip: %s\n", PHX_PLATFORM, chipName().c_str());
  Serial.printf(" Pool: %s (%s)\n", pool.domain.c_str(), pool.tls ? "HTTPS" : "HTTP");
  Serial.println(" NOTE: local reports are not consensus-valid PoI evidence.");
  Serial.println("===================================================");

  if (!pool.valid) {
    Serial.println("[fatal] POOL_DOMAIN is empty or invalid");
    return;
  }
  if (!pool.tls && !isLoopbackHost(pool.host)) {
    Serial.println("[warning] plain HTTP on a public pool; use https:// in POOL_DOMAIN");
  }
  if (pool.tls && !isLoopbackHost(pool.host) && !POOL_TLS_VERIFY) {
    Serial.println("[warning] certificate verification is off on a public pool");
  }
  if (POOL_TLS_VERIFY && !pool.tls) {
    Serial.println("[warning] POOL_TLS_VERIFY=true but POOL_DOMAIN uses HTTP");
  }

  if (!connectWifi()) {
    Serial.println("[fatal] no Wi-Fi network available; check SSID/password");
  }
  tryTimeSync();
  registerWorker();
}

void loop() {
  ensureWifi();
  if (WiFi.status() != WL_CONNECTED) {
    blink(150);
    return;
  }

  if (!timeSynced && millis() - lastTimeAttemptMs >= 60000) tryTimeSync();

  if (!registered) {
    blink(400);
    if (millis() - lastRegisterMs >= RECONNECT_INTERVAL_MS) registerWorker();
    return;
  }

  if (millis() - lastProbeMs >= PROBE_INTERVAL_MS) probeNetwork();
  if (millis() - lastBandwidthTestMs >= BANDWIDTH_TEST_INTERVAL_MS) runBandwidthTest();
  if (millis() - lastSubmitMs >= SUBMIT_INTERVAL_MS) submitWork();
  if (millis() - lastStatusMs >= STATUS_INTERVAL_MS) refreshStatus();

  blink(2000);
}
