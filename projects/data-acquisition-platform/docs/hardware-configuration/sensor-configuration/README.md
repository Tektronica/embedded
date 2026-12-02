# Configure Local Instruments

`python/config.json` lists instruments physically connected to the Raspberry Pi under `acquisition.local_instruments`. Each entry has a stable `instrument_id`, the instrument's domain `instrument_type`, a local hardware `adapter`, and optional adapter-specific options. Remote ESP32 instruments are enrolled by their node and are not listed here. `init.sh` copies `config.example.json` when `config.json` is missing; it includes an AM2302 and temperature-alarm example to edit or remove for your setup. The local config is ignored by Git.

```json
{
  "acquisition": {
    "local_instruments": [
      {
        "instrument_id": "ambient-01",
        "instrument_type": "temperature_humidity",
        "adapter": "am2302",
        "gpio": 4
      }
    ]
  }
}
```

`instrument_id` is the stable identity used by observations and history. `instrument_type` defines the streams the instrument can produce; `adapter` selects the local driver and is not part of the domain identity. A physical instrument can be moved or renamed without changing its ID or history. `display_name` and `location_id` are optional operator metadata; when omitted, the ID and `unassigned` are shown. Set either in the authenticated dashboard or with the CLI:

If metadata was already saved in the database, omitting it from a later config edit does not erase it. In the dashboard, clear both fields and save to restore the instrument ID and `unassigned` location.

```bash
.venv/bin/data-acquisition-registry set-name <instrument-id> <display-name>
.venv/bin/data-acquisition-registry set-location <instrument-id> <location-id>
```

The CLI and dashboard write only instrument/node metadata; acquisition remains the only observation writer. To list registered nodes and instruments:

```bash
.venv/bin/data-acquisition-registry list
```

The `instrument_type` must match the type produced by the selected adapter. Unknown adapters, mismatched types, unsupported options, and invalid option types or ranges stop startup as configuration errors. A local instrument that fails its first hardware read is logged and skipped; restart acquisition after connecting or repairing it.

| Adapter | Required `instrument_type` | Options | Defaults |
| --- | --- | --- | --- |
| `am2302` | `temperature_humidity` | `gpio` (BCM pin 0–27) | 4 |
| `bme280` | `pressure` | `i2c_address` (7-bit address) | 118 |
| `sgp30` | `air_quality` | none | fixed I²C address |
| `veml6075` | `uv` | none | fixed I²C address |
| `bh1750` | `light` | none | fixed I²C address |
| `ds18b20` | `probe_temperature` | `index` (non-negative probe index) | 0 |
| `as3935` | `lightning` | `i2c_address` (7-bit address) | 3 |
| `anemometer` | `wind` | `gpio`, `meters_per_second_per_hz` (>0), `gust_window_seconds` (>0) | 17, 2.4, 300 |
| `rain-gauge` | `rainfall` | `gpio`, `mm_per_tip` (>0) | 27, 0.2794 |
| `wind-vane` | `wind` | `adc_address`, `channel` (0–3) | 72, 0 |
| `soil-moisture` | `soil_moisture` | `adc_address`, `channel`, `dry_voltage`, `wet_voltage` | 72, 1, 2.8, 1.2 |

JSON has no hexadecimal integer literals, so I²C addresses are decimal integers. The service accepts integers from 0 to 127; a string such as `"0x76"` is rejected.

| Hex | Decimal | Used by |
| --- | ---: | --- |
| `0x03` | 3 | `as3935` default |
| `0x48` | 72 | `adc_address` default |
| `0x76` | 118 | `bme280` default |
| `0x77` | 119 | `bme280` with SDO pulled high |

Example entries:

```json
{ "instrument_id": "pressure-workshop-01", "instrument_type": "pressure", "adapter": "bme280", "location_id": "workshop", "i2c_address": 118 }
```

```json
{ "instrument_id": "wind-roof-01", "instrument_type": "wind", "adapter": "anemometer", "location_id": "roof", "gpio": 17, "meters_per_second_per_hz": 2.4 }
```

```json
{ "instrument_id": "rain-roof-01", "instrument_type": "rainfall", "adapter": "rain-gauge", "location_id": "roof", "gpio": 27, "mm_per_tip": 0.2794 }
```

One instrument type can have several local adapters that produce the same domain streams. The acquisition scheduler polls every detected local instrument and writes its observations through the same persistence boundary used by remote ingestion. See [Remote ESP32 nodes](../remote-sensors/README.md) to enroll remote instruments, and [Choose sensors](../sensor-selection/README.md) for hardware selection and calibration.
