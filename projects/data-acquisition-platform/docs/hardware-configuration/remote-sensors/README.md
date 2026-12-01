# Remote ESP32 sensors

Local Raspberry Pi sensors and remote ESP32 sensors use the same acquisition process, measurement catalog, validation, and SQLite writer. Local adapters are polled by the Pi's scheduler; remote devices push readings over HTTP. The web dashboard reads stored records and permits authenticated edits to node/device display names and locations; acquisition remains the only observation writer.

The HTTP body uses an application-specific envelope containing SenML-style measurement records. It is not strict `application/senml+json`: the application adds sensor IDs, measurement IDs, and timestamps, while `n`, `u`, and `v` follow SenML conventions.

The PlatformIO Arduino firmware for the initial AM2302 remote node is in [fw/](../../../fw/README.md). It can be built and its portable protocol/application logic tested without the ESP32 board; physical integration checks remain pending until hardware is available.

## Pair a device

Configure a station-level pairing secret in `python/.env`:

```text
WEATHER_SENSOR_PAIRING_TOKEN=<random secret of at least 32 characters>
```

The pairing secret is only for enrollment. Each ESP32 has a stable `device_id` and reports a manifest of stable, device-local `sensor_key` values and supported sensor types:

```http
POST /v1/enroll HTTP/1.1
Host: <pi-address>:8765
Authorization: Bearer <station pairing secret>
Content-Type: application/json

{
  "device_id": "esp32-node-01",
  "sensors": [
    {"sensor_key": "temp-humidity", "sensor_type": "temperature_humidity"},
    {"sensor_key": "wind", "sensor_type": "wind"}
  ]
}
```

The Pi registers the device and sensors, assigns stable `sensor_id` values, and returns a unique device credential:

```json
{
  "device_id": "esp32-node-01",
  "credential": "<device credential>",
  "sensors": [
    {"sensor_key": "temp-humidity", "sensor_id": "<pi-assigned-id>"},
    {"sensor_key": "wind", "sensor_id": "<pi-assigned-id>"}
  ]
}
```

Store the credential and assigned sensor IDs in ESP32 NVS. Re-enrolling the same device with the same sensor keys and types rotates its credential but preserves the sensor IDs. New keys are registered as new sensors; changing the type of an existing key is rejected. The Pi stores only the credential hash.

Set physical locations on the Pi, not in telemetry:

```bash
.venv/bin/data-acquisition-devices list
.venv/bin/data-acquisition-devices set-location <sensor-id> <location-id>
.venv/bin/data-acquisition-devices set-name <sensor-id> <display-name>
```

The same commands can assign locations and names to local Pi sensors. A location starts as `unassigned`. Changing a display name does not change the stable sensor ID or its history.

The Pi can retain `WEATHER_SENSOR_PAIRING_TOKEN` to enroll future devices. Removing it and restarting acquisition disables new pairings while existing devices can continue reporting. Re-pairing requires the station pairing secret and invalidates the device's previous credential.

## Send readings

Send `POST http://<pi-address>:8765/v1/readings` with the device credential:

```text
Authorization: Bearer <device credential>
Content-Type: application/json
```

The credential identifies the device; do not send `device_id` or location in telemetry. Include the Pi-assigned sensor ID for each sensor and a stable UUID and measurement timestamp for every reading:

```json
{
  "sensors": [
    {
      "sensor_id": "<pi-assigned-id>",
      "measurements": [
        {
          "id": "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
          "observed_at": "2026-11-30T12:00:00Z",
          "n": "air-temperature",
          "u": "Cel",
          "v": 21.6
        },
        {
          "id": "064c253e-fca2-4c5c-90d8-6f7a43d451b2",
          "observed_at": "2026-11-30T12:00:00Z",
          "n": "relative-humidity",
          "u": "%RH",
          "v": 48.2
        }
      ]
    }
  ]
}
```

The `n` value must match a property key supported by the registered sensor type, such as `air-temperature`, `relative-humidity`, or `wind-speed`. The `u` value uses a SenML unit symbol; the Pi maps it to the property's canonical unit (for example, `Cel` to kelvin and `%RH` to a unitless fraction). Property names and units are validated independently. `quality` and non-negative `uncertainty` may also be supplied per measurement.

The Pi derives ingestion time when it receives the record and stores it separately from `observed_at`. Keep each measurement ID unchanged when retrying; reusing an ID with different contents is rejected. A request may contain at most 16 sensors, 32 measurements total, and 16 KiB.

- `202` means accepted. `stored` is the number of newly inserted measurements; `0` means all were already stored.
- `400`, `401`, `404`, `411`, `413`, or `415` means the request or authentication is invalid.
- `403` means a sensor is not registered to the authenticated device.
- `409` means an existing measurement ID was reused with different contents, or enrollment conflicts with the registry.
- `422` means the sensor type, property name, or unit is unsupported.
- `503` means registration or storage failed; retry readings with the same measurement IDs.

## Network and provisioning

Provision Wi-Fi credentials during initial device setup. The current firmware reads them from the ignored local `fw/include/weather_station_secrets.h` header and embeds them in the firmware image; it does not yet provision Wi-Fi credentials into NVS. Keep that header and flashed firmware private, and use a stable Pi hostname or DHCP reservation. Device credentials and Pi-assigned sensor IDs are stored in NVS. Captive-portal provisioning and automatic discovery are deferred until setup experience justifies them.

The listener defaults to `0.0.0.0:8765`; set `ingestion.host` and `ingestion.port` in `config.json` if needed. Do not forward the port from the public internet. The listener uses plain HTTP, so bearer credentials are exposed on the network; use a trusted WPA-protected LAN, or add TLS before using an untrusted network.

The device credential is revocable without deleting measurement history:

```bash
.venv/bin/data-acquisition-devices revoke <device-id>
```
