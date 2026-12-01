# ESP32 Environmental Node Example

This application-specific PlatformIO example runs on an ESP32-WROOM-32 development board. The initial remote node reads the
AM2302/DHT22 already supported by the Raspberry Pi project, pairs with the Pi, and sends telemetry
to the existing acquisition HTTP API. The firmware can be cross-compiled and its portable logic
can be tested without an ESP32 board.

## Architecture

`src/core/` contains the platform-independent application and protocol logic. `AcquisitionNode`
coordinates sensor sources, profile persistence, the Pi API, UTC time, and UUID generation through
small interfaces; it validates the Pi-assigned sensor bindings and retains a failed telemetry batch
so retries reuse the original observation IDs.

`src/esp32/Adapters` implements those interfaces using the Arduino Wi-Fi/HTTP client, Preferences
NVS, ESP32 random generator, and AM2302 driver. `src/main.cpp` is the composition root. Dependencies
point inward: core code does not include Arduino headers or call hardware APIs.

This uses ports-and-adapters / dependency inversion where it improves testability. `InstrumentSource`
allows another sensor strategy to be added without changing pairing or transport; the Pi HTTP and
NVS implementations are adapters. It intentionally avoids a framework or additional pattern layer
for this single-node firmware.

## Wire contract and standards

The request is an application-specific envelope, not strict SenML JSON. Individual observations
use SenML RFC 8428 `n`, `u`, and `v` conventions; the envelope adds the Pi-assigned
`instrument_id`, observation UUIDv4 `id`, and `observed_at` timestamp. The Pi remains authoritative
for node and instrument identity, metadata, stream validation, canonical units, ingestion time, and
persistence. See [Remote ESP32 nodes](../docs/hardware-configuration/remote-sensors/README.md)
for the exact requests, supported units, limits, and responses.

The node ID is derived from the ESP32 eFuse MAC. Pairing returns a per-node bearer credential
and stable instrument IDs, which are saved together in NVS. Observation times are UTC RFC 3339 strings;
the firmware waits for NTP synchronization rather than sending an invented timestamp. A failed
telemetry request is retried with the same IDs while the device remains powered. The pending batch
is RAM-only, so a power loss can discard an unsent sample.

The current Pi endpoint is plain HTTP. Use only a trusted WPA-protected LAN; bearer credentials are
not encrypted in transit. The firmware rejects an HTTPS URL rather than implying TLS support that
the current ingestion service does not provide. Do not expose the listener to the public internet.

## Configure and build

Use PlatformIO Core or the VS Code PlatformIO extension. From the repository root:

```bash
cd projects/data-acquisition-platform/fw
cp include/data_acquisition_secrets.example.h include/data_acquisition_secrets.h
```

Edit the ignored `data_acquisition_secrets.h` with the Wi-Fi SSID/password and the node pairing
token configured in `python/.env`. The token must be at least 32 characters. Set the hub base URL
and confirm the AM2302 GPIO against the exact development-board pinout. The default target is the
generic `esp32dev` board definition; verify it against the board that arrives.

```bash
pio run -e esp32dev
pio check -e esp32dev
pio run -e esp32dev -t upload
pio device monitor -e esp32dev -b 115200
```

Keep the pairing token only for first enrollment. After the Pi has paired the node, remove the
token value from the local header, rebuild, and reflash; the issued node credential and instrument
IDs remain in NVS. To deliberately pair again after revocation or profile corruption, erase the
device flash and upload a build that has the pairing token configured.

The initial instrument manifest contains one `temperature_humidity` instrument with key
`temp-humidity`. To add an instrument, provide another `InstrumentSource`, add it to the
composition in `main.cpp`, and test its stream adapter; the Pi assigns its instrument ID during
enrollment.

## Tests and coverage

```bash
pio test -e native
bash scripts/check_coverage.sh
```

Native tests use fakes for the Pi API, NVS profile store, clock, UUID generator, and sensor ports.
The coverage command enforces 100% executable line coverage and more than 90% branch coverage for
the hardware-independent `src/core/` application and protocol code. Arduino/ESP32 adapter code is
cross-compiled by the firmware build, but hardware behavior cannot be validated until a
board and sensor are available. Static analysis skips SDK packages and suppresses one known
cppcheck preprocessor-parser error in ArduinoJson's macro header; this is not a source diagnostic.
This is a deliberate boundary, not a claim of hardware integration coverage.

## Hardware checks when the board arrives

- Confirm the exact board maps to the `esp32dev` PlatformIO target and verify the configured GPIO.
- Wire the AM2302 data line to a 3.3 V-compatible GPIO with a common ground; do not apply 5 V to an
  ESP32 GPIO. Follow the specific breakout's pull-up and supply requirements.
- Confirm Wi-Fi association, NTP synchronization, first pairing, and NVS persistence after reboot.
- Verify the Pi receives temperature and humidity with its assigned sensor ID and stores the same
  readings as the local acquisition path.
- Interrupt Wi-Fi during a post, restore it, and verify retry uses the original observation IDs.
- Revoke the device on the Pi and confirm the firmware does not silently re-pair or bypass
  revocation.
