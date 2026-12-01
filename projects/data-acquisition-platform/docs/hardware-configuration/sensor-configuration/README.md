# Configure Sensors

`projects/data-acquisition-platform/python/config.json` lists enabled local sensors under `sensors.devices`. Local devices have an ID, model, and model-specific options such as pins and calibration values. Remote ESP32 sensors are discovered through the pairing handshake instead of being listed here. `init.sh` copies `config.example.json` to `config.json` when the file is missing. `config.json` is ignored by Git.

```json
{
  "sensors": {
    "devices": [
      {
        "id": "ambient-outdoor-01",
        "name": "Outdoor ambient",
        "source": "local",
        "model": "am2302",
        "location_id": "outdoor",
        "gpio": 4
      }
    ]
  }
}
```

`id` is a stable, unique device identifier, not the device model or a generated display name. Choose a meaningful ID that remains stable if you replace the hardware, such as `ambient-outdoor-01` or `camera-driveway-01`; use a different ID for each physical device. Use the optional `name` for the label people see in the dashboard. This separates stable identity from a changeable human-friendly name. Remote device IDs are assigned when pairing and do not belong in this file; remote sensor names default to their pairing key and can be changed with `data-acquisition-devices set-name <sensor_id> <name>`.

`location_id` describes where the physical device is installed, not where its hub is. It defaults to `unassigned`; set it to a stable location key such as `outdoor`, `greenhouse`, or `workshop`. For an already registered sensor, either set `location_id` in `config.json` and restart acquisition, or use `data-acquisition-devices set-location <sensor_id> <location_id>`. A configured value is synchronized on each startup; when the setting is omitted, the database value—including one set with the CLI—is retained. Apply the actual physical location rather than assuming the hub’s location.

The optional `name` is a human-facing label, while `id` remains the stable record key. Changing `name` does not break stored history. It can be set in `config.json` or with `data-acquisition-devices set-name <sensor_id> <name>`; as with locations, an omitted config field preserves a value set with the CLI.

For local entries, `source` defaults to `local`; the model must be in the factory catalog, and only options supported by that model are accepted. Unknown models, unknown options, and invalid option types or ranges stop startup as configuration errors. A boolean is not accepted where a number is required. A local sensor that fails its first hardware read is logged as not detected and skipped. If no local sensor responds, no remote sensor is paired, and pairing is disabled, acquisition exits and systemd retries after 60 seconds.

Remote ESP32 sensors are discovered and registered through a pairing handshake, not `sensors.devices`. Their identities and credential status are stored by acquisition in SQLite. See [Remote ESP32 sensors](../remote-sensors/README.md) for pairing and telemetry details.

Supported model options:

| Model           | Options                                                             | Defaults            |
| --------------- | ------------------------------------------------------------------- | ------------------- |
| `am2302`        | `gpio` (BCM pin 0–27)                                               | 4                   |
| `bme280`        | `i2c_address` (7-bit address)                                       | `118`               |
| `sgp30`         | None                                                                | fixed I²C address   |
| `veml6075`      | None                                                                | fixed I²C address   |
| `bh1750`        | None                                                                | fixed I²C address   |
| `ds18b20`       | `index` (non-negative probe index)                                  | 0                   |
| `as3935`        | `i2c_address` (7-bit address)                                       | `3`                 |
| `anemometer`    | `gpio`, `meters_per_second_per_hz` (>0), `gust_window_seconds` (>0) | 17, 2.4, 300        |
| `rain-gauge`    | `gpio`, `mm_per_tip` (>0)                                           | 27, 0.2794          |
| `wind-vane`     | `adc_address`, `channel` (0–3)                                      | `72`, 0             |
| `soil-moisture` | `adc_address`, `channel`, `dry_voltage`, `wet_voltage`              | `72`, 1, 2.8, 1.2   |

## I²C addresses in decimal

JSON has no hex literals, so write an I²C address as a decimal integer. The acquisition service accepts integers from 0 to 127. A string such as `"0x76"` is rejected.

| Hex    | Decimal | Used by                      |
| ------ | ------- | ---------------------------- |
| `0x03` | 3       | `as3935` default             |
| `0x48` | 72      | `adc_address` default        |
| `0x76` | 118     | `bme280` default             |
| `0x77` | 119     | `bme280` with SDO pulled high |

## Example devices

JSON has no comments, so these are the supported sensors as copy-ready entries. Add the ones you connect to `sensors.devices`. Pins, addresses, and calibration values are examples.

```json
{ "id": "ambient-pressure-01", "model": "bme280", "location_id": "workshop", "i2c_address": 118 }
```

```json
{ "id": "wind-speed-01", "model": "anemometer", "location_id": "roof", "gpio": 17, "meters_per_second_per_hz": 2.4 }
```

```json
{ "id": "rain-gauge-01", "model": "rain-gauge", "location_id": "roof", "gpio": 27, "mm_per_tip": 0.2794 }
```

At startup the acquisition service builds every local entry and keeps only the sensors that answer a first read. An unplugged local sensor is left out; restart the service after plugging one in. Remote sensors remain registered in SQLite while their ESP32 is offline. Entries in `sensors.devices` are separated by commas. See [Remote ESP32 sensors](../remote-sensors/README.md) to pair a device.

For analog calibration and hardware choices, see [Choose sensors](../sensor-selection/README.md).
