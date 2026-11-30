# Flashing Guide

## Option 1: Arduino IDE 2.x

1. Install Arduino IDE 2.x from <https://www.arduino.cc/en/software>.
2. Add the board package URL:
   - **File → Preferences → Additional boards manager URLs**
   - ESP32: `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
   - ESP8266: `http://arduino.esp8266.com/stable/package_esp8266com_index.json`
3. Open **Tools → Board → Boards Manager**, search and install:
   - `esp32` by Espressif Systems (for all ESP32/C3/S3/C6/H2 and LOLIN32 boards), or
   - `esp8266` by ESP8266 Community (for LOLIN/Wemos D1 mini).
4. Select your board and port under **Tools**.
5. Open `ESP32-Miner.ino`, edit the `CONFIGURATION` block, then click **Upload**.
6. Open **Serial Monitor**, set **115200 baud**, and press the board reset button.

For native-USB ESP32-C3/S3 boards, set **Tools → USB CDC On Boot → Enabled** if no port is listed.

## Option 2: arduino-cli

Install arduino-cli from <https://github.com/arduino/arduino-cli>, then:

```bash
arduino-cli config init
arduino-cli config add board_manager.additional_urls \
  https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core update-index
arduino-cli core install esp32:esp32

# List connected boards to find the port
arduino-cli board list

# Compile (example: ESP32-C3)
arduino-cli compile --fqbn esp32:esp32:esp32c3 ESP32-Miner

# Upload
arduino-cli upload -p /dev/ttyUSB0 --fqbn esp32:esp32:esp32c3 ESP32-Miner

# Monitor
arduino-cli monitor -p /dev/ttyUSB0 -c baudrate=115200
```

Useful FQBNs:

| Board | FQBN |
|---|---|
| ESP32 DevKit | `esp32:esp32:esp32` |
| ESP32-C3 DevKit | `esp32:esp32:esp32c3` |
| ESP32-S3 DevKit | `esp32:esp32:esp32s3` |
| ESP32-C6 DevKit | `esp32:esp32:esp32c6` |
| LOLIN32 | `esp32:esp32:lolin32` |

For ESP8266, install `esp8266:esp8266` and use, for example, `esp8266:esp8266:d1_mini` (LOLIN/Wemos D1 mini).

## Option 3: PlatformIO

Create `platformio.ini` next to the sketch folder:

```ini
[env:esp32dev]
platform = espressif32
board = esp32dev
framework = arduino
monitor_speed = 115200

[env:esp32c3]
platform = espressif32
board = esp32-c3-devkitm-1
framework = arduino
monitor_speed = 115200

[env:esp32s3]
platform = espressif32
board = esp32-s3-devkitc-1
framework = arduino
monitor_speed = 115200
build_flags = -DARDUINO_USB_CDC_ON_BOOT=1   ; native USB boards only
```

Then:

```bash
pio run -e esp32c3 -t upload
pio device monitor -b 115200
```

## Expected first run

```text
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
[pool] status: units=6 estimated_atoms=0 paid_atoms=0
```

A first submission happens after `SUBMIT_INTERVAL_MS` (60 seconds by default). `estimated_atoms=0` is normal until the pool has attested evidence and completed a reward cycle.

## Before deploying

- Replace all placeholder credentials and the payout address locally.
- Confirm the pool's clock and `POOL_EPOCH_SECONDS` agree with the sketch.
- Use HTTPS in `POOL_DOMAIN` if the pool is not on loopback. `POOL_TLS_VERIFY = true` verifies automatically with the core's built-in CA bundle; no PEM or extra certificate file is needed. For a private/self-signed CA, set `POOL_TLS_VERIFY = false`.
- Verify the worker appears on the pool dashboard after one or two submit intervals.
- See [Troubleshooting](TROUBLESHOOTING.md) if any step fails.
