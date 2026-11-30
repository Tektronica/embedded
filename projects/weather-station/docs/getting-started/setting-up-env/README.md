# Set Up Python Environments

Run commands from `projects/weather-station/python`. The packages are installed separately so hardware dependencies stay out of the web and notification environments.

`init.sh` rebuilds the environments and creates `.env` and `config.json` from their templates when they're missing. It uses `uv` when installed, which honors `.python-version`, and falls back to `python3 -m venv` with Python 3.12 or newer. Each run deletes and recreates the named environments.

```bash
./init.sh services                  # .venv-acquisition, .venv-web, .venv-notifications
./init.sh services web              # one service only
./init.sh dev                       # .venv, every package editable plus test dependencies
```

To set up manually instead:

```bash
python3 -m venv .venv-acquisition
python3 -m venv .venv-web
python3 -m venv .venv-notifications

mkdir -p shared/build acquisition/build web/build notifications/build
.venv-acquisition/bin/python -m pip install ./shared ./acquisition
.venv-web/bin/python -m pip install ./shared ./web
.venv-notifications/bin/python -m pip install ./shared ./notifications
```

For development, use one environment with the packages editable and test dependencies installed:

```bash
python3 -m venv .venv
source .venv/bin/activate
mkdir -p shared/build acquisition/build web/build notifications/build
python -m pip install -r requirements-dev.txt
```

Editable-install metadata is written to each package's ignored `build/` directory, keeping `src/` limited to source files.

Copy the templates only when there isn't already a local file:

```bash
cp -n .env.example .env
cp -n config.example.json config.json
```

`.env` holds SMTP credentials and, while pairing ESP32 devices, the station-level `WEATHER_SENSOR_PAIRING_TOKEN`. The Pi stores individual device credential hashes in SQLite; no per-device IDs or tokens belong in `.env`. Edit the file in a local editor and keep all credentials out of `config.json` and source control. `python-dotenv` loads `.env` from the service working directory; `.env.local` is not loaded automatically. See [the existing-installation upgrade guide](../upgrading-existing-installation/README.md) before replacing or modifying a populated `.env`.

`config.json` holds everything else. It is read from the working directory and ignored by Git:

| Key | Read by | Default |
| --- | --- | --- |
| `storage.database_path` | all three services | `instance/weather.sqlite3` |
| `sensors.interval_seconds` | acquisition | 60 |
| `sensors.retention_days` | acquisition | 30 |
| `sensors.devices` | acquisition | empty list |
| `ingestion.host`, `ingestion.port` | acquisition | `0.0.0.0`, `8765` |
| `status.stale_after_minutes` | web, alarms | 5 |
| `display.temperature_unit` | web, digest, alarms | `"celsius"` (or `"fahrenheit"`) |
| `email.smtp_host`, `email.recipients` | notifications | required |
| `email.smtp_port` | notifications | 465 |
| `alarms` | alarms | empty list |

Unknown sections and keys stop the service at startup, so a typo is reported instead of ignored. `storage.database_path` is relative to the shared working directory. systemd units set that directory to the Python project root so acquisition, web, and notifications use the same SQLite file.

For ESP32 push sensors, configure the device and ingestion listener as described in [Remote ESP32 sensors](../../hardware-configuration/remote-sensors/README.md).
