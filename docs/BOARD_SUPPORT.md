# Board Support

The sketch is written against the two official Arduino cores. It avoids board-specific GPIOs, PSRAM, and core-specific Wi-Fi APIs, so one source file serves all listed boards.

## Supported cores and boards

| Core | Board package entry | Example boards | Status |
|---|---|---|---|
| Arduino-ESP32 2.x / 3.x | `esp32:esp32` | ESP32-WROOM-32, ESP32-WROVER | Reference platform |
| Arduino-ESP32 2.x / 3.x | `esp32:esp32:esp32c3` | ESP32-C3-DevKitM-1, C3 supermini | Supported |
| Arduino-ESP32 2.x / 3.x | `esp32:esp32:esp32s3` | ESP32-S3-DevKitC-1, S3 supermini | Supported |
| Arduino-ESP32 2.x / 3.x | `esp32:esp32:esp32c6` | ESP32-C6-DevKitC-1 | Supported |
| Arduino-ESP32 2.x / 3.x | `esp32:esp32:esp32h2` | ESP32-H2-DevKitM-1 | Supported |
| Arduino-ESP32 2.x / 3.x | `esp32:esp32:lolin32` | LOLIN32, Wemos D1 mini32 | Supported |
| Arduino-ESP8266 3.x+ | `esp8266:esp8266` | LOLIN/Wemos D1 mini, NodeMCU v2 | Supported; TLS needs core 3.x |

Any other board that selects one of these cores will compile as long as it provides `WiFi`, `WiFiClient`, and `WiFiClientSecure`.

## Built-in LED

`STATUS_LED_PIN = -1` uses the core's `LED_BUILTIN` definition, which is correct for most boards. Override it only if your board has no definition or you want an external LED.

| Board | Typical LED GPIO | Polarity | Setting |
|---|---:|---|---|
| ESP32 DevKit v1 | 2 | Active low | defaults are correct |
| ESP32-C3-DevKitM-1 | 8 | varies by board | check schematic; flip `STATUS_LED_ACTIVE_LOW` if inverted |
| ESP32-S3-DevKitC-1 | 48 (RGB or single LED) | often active high | set `STATUS_LED_ACTIVE_LOW = false` |
| LOLIN32 / D1 mini32 | 2 | Active low | defaults are correct |
| Wemos D1 mini (ESP8266) | 2 (D4) | Active low | defaults are correct |

Blink patterns:

| Pattern | Meaning |
|---|---|
| 150 ms on/off | Wi-Fi link down, reconnecting |
| 400 ms on/off | Wi-Fi up, registering with the pool |
| 2000 ms on/off | Registered and running normally |

## USB and upload notes

- **ESP32-C3 / S3 native USB:** if no serial port appears, set ** Tools → USB CDC On Boot → Enabled** (Arduino IDE) or build with `-DARDUINO_USB_CDC_ON_BOOT=1`. Boards with a separate USB-UART chip do not need this.
- **ESP8266:** select the correct flash size and upload speed; 115200 is usually safe.
- Hold the board's `BOOT`/`GPIO0` button during upload only if automatic reset into the bootloader fails.
- After upload, press `EN`/`RST` if the monitor shows no startup banner.

## Power and network

- Use a stable 5 V supply capable of at least 500 mA. Wi-Fi peaks can brown out weak USB ports; symptoms include random reboots during `wifi` connect or TLS handshakes.
- The board needs a **2.4 GHz** Wi-Fi network. ESP32 and ESP8266 cannot join 5 GHz-only SSIDs.
- NTP requires outbound UDP port 123. If NTP is blocked, set `REQUIRE_TIME_SYNC = false` for local testing and use an epoch source the pool accepts.
- Keep the antenna area clear of metal enclosures and large ground planes to preserve RSSI.

## Memory

The sketch keeps only small `String` buffers (HTTP responses are capped at 8192 bytes), so it runs on boards with minimal free heap. Avoid enabling verbose serial logging on battery-powered deployments; serial output costs time and power.

## Limitations

- Ethernet and PPP are not supported by this sketch; it is Wi-Fi only.
- ESP32-H2 is Thread/Zigbee focused and may not have a 2.4 GHz Wi-Fi radio on every module variant; check your module datasheet.
- No OTA update mechanism is included. Add one only if you can authenticate the firmware.
