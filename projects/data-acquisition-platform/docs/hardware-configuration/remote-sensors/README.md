# Remote ESP32 Nodes

Local Raspberry Pi instruments and remote ESP32 instruments share the same domain model, acquisition validation, and SQLite writer. The Pi scheduler polls local adapters; remote nodes push observations to the acquisition service. Both paths register instruments and persist observations through acquisition. The web app and notifications consume persisted records.

The HTTP API uses a small application-specific envelope with SenML-style `n`, `u`, and `v` fields. It is not strict `application/senml+json`: the platform adds node and instrument identities, observation IDs, and timestamps.

The initial PlatformIO firmware reads one AM2302 instrument. See [the firmware README](../../../fw/README.md) to configure and build it.

## Enroll a node

Set a station pairing secret in `python/.env`:

```text
ACQUISITION_PAIRING_TOKEN=<random secret of at least 32 characters>
```

The remote node sends a stable node ID and a manifest of stable, node-local instrument keys and instrument types:

```http
POST /v1/enroll HTTP/1.1
Host: <pi-address>:8765
Authorization: Bearer <station pairing secret>
Content-Type: application/json

{
  "node_id": "esp32-node-01",
  "instruments": [
    {"instrument_key": "temp-humidity", "instrument_type": "temperature_humidity"},
    {"instrument_key": "wind", "instrument_type": "wind"}
  ]
}
```

The Pi registers the node and its instruments, assigns stable instrument IDs, and returns a per-node credential:

```json
{
  "node_id": "esp32-node-01",
  "credential": "<node credential>",
  "instruments": [
    {"instrument_key": "temp-humidity", "instrument_id": "<pi-assigned-id>"},
    {"instrument_key": "wind", "instrument_id": "<pi-assigned-id>"}
  ]
}
```

Store the credential and instrument IDs in ESP32 NVS. Re-enrolling the same node with the same keys and types rotates its credential but preserves the instrument IDs. New keys register new instruments; changing an existing key's type is rejected. The Pi stores only a hash of the node credential.

Use the registry CLI to inspect registrations or edit metadata:

```bash
.venv/bin/data-acquisition-registry list
.venv/bin/data-acquisition-registry set-location <instrument-id> <location-id>
.venv/bin/data-acquisition-registry set-name <instrument-id> <display-name>
.venv/bin/data-acquisition-registry disable-node <node-id>
```

An instrument's location describes where it is installed, not the location of its node. Local and remote instruments use the same metadata fields; changing a display name does not change the instrument ID or its history. Disabled nodes cannot authenticate telemetry. Enrolling again re-enables the node and rotates its credential.

The Pi can retain `ACQUISITION_PAIRING_TOKEN` to enroll future nodes. Removing it and restarting acquisition disables new enrollment while already enrolled nodes can continue reporting.

## Send observations

Send `POST http://<pi-address>:8765/v1/observations` with the node credential:

```text
Authorization: Bearer <node credential>
Content-Type: application/json
```

The credential identifies the node, so telemetry does not include `node_id` or location. Each instrument entry uses the Pi-assigned `instrument_id`; every observation has a stable UUID and an ISO 8601 timestamp:

```json
{
  "instruments": [
    {
      "instrument_id": "<pi-assigned-id>",
      "observations": [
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

The `n` field is a stream key supported by the registered instrument type. The `u` field uses a supported SenML unit symbol; acquisition validates it against the stream and stores the value in its canonical unit (for example, `Cel` is converted to kelvin and `%RH` to a unitless fraction). Optional `quality` and non-negative `uncertainty` fields may be included. `observed_at` must include a timezone. Keep each observation ID unchanged when retrying; reusing an ID with different content is rejected.

Limits are 16 instruments, 32 observations, and 16 KiB per request.

| Status | Meaning |
| --- | --- |
| `202` | Accepted; `stored` is the number of newly inserted observations and may be zero for retries. |
| `400`, `411`, `413`, `415` | Invalid payload, missing content length, oversized request, or wrong content type. |
| `401` | Missing or invalid credential. |
| `403` | An instrument is not registered to the authenticated node. |
| `404` | Unknown endpoint. |
| `409` | An observation ID was reused with different content, or enrollment conflicts with the registry. |
| `422` | Instrument type, stream key, or unit is unsupported. |
| `503` | Enrollment, authentication, or storage failed; retry observations with the same IDs. |

## Network and provisioning

Provision Wi-Fi credentials during device setup. The current firmware reads them from the ignored local `fw/include/data_acquisition_secrets.h` header and embeds them in the image; it does not yet provision Wi-Fi credentials into NVS. Keep the header and flashed firmware private, and use a stable Pi hostname or DHCP reservation. Node credentials and Pi-assigned instrument IDs are stored in NVS.

The listener defaults to `0.0.0.0:8765`; set `ingestion.host` and `ingestion.port` in `config.json` if needed. Do not forward the port from the public internet. The listener uses plain HTTP, so bearer credentials are exposed on the network; use a trusted WPA-protected LAN or add TLS before using an untrusted network.

Firmware disables Wi-Fi modem sleep (`WiFi.setSleep(false)`) so the node stays reachable for inbound ARP and ICMP without the AP buffering frames until the next DTIM beacon; see [troubleshooting](../../operations/troubleshooting/README.md#pi-reaches-the-esp32-over-ethernet-but-not-wi-fi) for the failure mode this avoids.
