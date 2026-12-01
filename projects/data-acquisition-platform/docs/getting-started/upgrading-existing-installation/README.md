# Update an Existing Installation

Before deploying, make an off-device backup of `.env`, `config.json`, and the configured SQLite database. See [Back up and restore](../../operations/backup-and-restore/README.md) for a consistent SQLite copy.

## Switch an existing sparse checkout

The earlier Pi install selected `projects/weather-station` as its sparse-checkout path. `git pull` updates commits but does not change that selection. From the repository root, switch the checkout to the current project:

```bash
cd ~/embedded
git pull --ff-only
git sparse-checkout set projects/data-acquisition-platform
```

Copy the ignored environment file and database into the new project directory. Do not copy the old `config.json`: the configuration keys and domain model have changed, and unknown legacy keys now cause startup errors. Keep the old copy until the new deployment and database have been verified:

```bash
old=~/embedded/projects/weather-station/python
new=~/embedded/projects/data-acquisition-platform/python
mkdir -p "$new/instance"
if [ -f "$old/.env" ]; then cp -n "$old/.env" "$new/.env"; fi
if [ -d "$old/instance" ]; then cp -an "$old/instance/." "$new/instance/"; fi
cp -n "$new/config.example.json" "$new/config.json"
```

If the old database is outside `instance/`, copy it to the same relative path under the new Python directory. Do not copy `.venv` or `.deploy`; deployment creates a fresh runtime.

Make sure the copied `.env` has `WEB_ADMIN_USERNAME`, `WEB_ADMIN_PASSWORD`, and `WEB_SESSION_SECRET` set. All three are required to access the dashboard; the session secret must be at least 32 characters.

If the old `.env` contains `WEATHER_SENSOR_PAIRING_TOKEN`, rename it to `ACQUISITION_PAIRING_TOKEN`; the old variable name is not read. Deploy removes and disables the retired `weather-*` systemd units before installing the current `data-acquisition-*` units.

## Migrate `config.json`

Edit the new `config.json` before deployment. Keep `storage.database_path` pointed at the copied database so the acquisition service can migrate it in place. If the old installation used the default `instance/weather.sqlite3`, set that path explicitly; the new default is `instance/platform.sqlite3`. Preserve SMTP settings, recipients, stale intervals, and display preferences as appropriate.

Move local instrument entries from `sensors.devices` to `acquisition.local_instruments`. For each local entry, map `id` to `instrument_id`, `model` to `adapter`, and optional `name` to `display_name`; retain supported adapter-specific options and `location_id`. Remove `source`. Add the required `instrument_type` according to the adapter:

| Adapter | `instrument_type` |
| --- | --- |
| `am2302` | `temperature_humidity` |
| `bme280` | `pressure` |
| `sgp30` | `air_quality` |
| `veml6075` | `uv` |
| `bh1750` | `light` |
| `ds18b20` | `probe_temperature` |
| `as3935` | `lightning` |
| `anemometer`, `wind-vane` | `wind` |
| `rain-gauge` | `rainfall` |
| `soil-moisture` | `soil_moisture` |

For example:

```json
{
  "acquisition": {
    "poll_interval_seconds": 60,
    "retention_days": 30,
    "local_instruments": [
      {
        "instrument_id": "ambient-outdoor-01",
        "instrument_type": "temperature_humidity",
        "adapter": "am2302",
        "display_name": "Outdoor ambient",
        "location_id": "outdoor",
        "gpio": 4
      }
    ]
  }
}
```

Alarm entries also use the new vocabulary: rename `sensor` to `instrument_id` and `property` to `stream_key`. Keep the existing IDs so migrated history and rules continue to refer to the same instruments. Remote node registrations, credentials, instrument IDs, and observations are migrated from SQLite; do not recreate or rename them manually. See [local instrument configuration](../../hardware-configuration/sensor-configuration/README.md), [remote ESP32 nodes](../../hardware-configuration/remote-sensors/README.md), and [alarms](../../operations/alarms/README.md) for the current formats.

Run the update as the service user from the project directory:

```bash
cd ~/embedded/projects/data-acquisition-platform/python
./deploy.sh
```

Deployment stages the shared runtime before stopping services, backs up the database, and then switches the runtime and systemd units. It removes retired project units, installs the current `data-acquisition-*` units, and starts acquisition before the web application. Existing database records are retained and schema migrations run through the acquisition writer. Deploy does not clear observations, events, artifacts, registrations, or credentials.

If activation fails, the script attempts to restore the previous runtime, unit files, enabled/running states, and database. Do not remove the versioned release directory until the deployment has been verified.

## Verify and reboot

Check the current units and dashboard:

```bash
sudo systemctl --no-pager --full status data-acquisition.service data-acquisition-web.service data-acquisition-digest.timer data-acquisition-alarm.timer
curl -fsS -o /dev/null -w 'login HTTP %{http_code}\n' http://127.0.0.1:5000/login
sudo journalctl -b -u data-acquisition.service -u data-acquisition-web.service --no-pager | tail -60
```

Confirm acquisition and web are active and records continue to arrive. Then reboot and repeat the checks to verify startup supervision.

After confirming the new checkout and database work, remove the old checkout and its obsolete runtime files:

```bash
rm -rf ~/embedded/projects/weather-station
```
