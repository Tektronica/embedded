# Back Up, Restore, and Reset

Stop the acquisition writer before copying the SQLite file so the backup is consistent. From the repository root:

```bash
sudo systemctl stop weather-digest.timer weather-alarm.timer weather-digest.service weather-alarm.service weather-web.service weather-acquisition.service
cd projects/weather-station/python
cp .env .env.backup
cp config.json config.json.backup
cp instance/weather.sqlite3 instance/weather.sqlite3.backup
```

The `cp` line assumes the default database location; for a custom `storage.database_path`, back up that configured file instead. Copy the backups off the Pi. `.env` contains credentials, so store it privately and never commit it. The SQLite database can contain months of readings.

To restore, stop acquisition, web, and the notification timers, copy the saved files back to their original locations, and start `weather-acquisition.service` before `weather-web.service`, `weather-digest.timer`, and `weather-alarm.timer`.

## Clear measurement history but keep sensor registrations

This removes readings only. Device credentials, sensor IDs, locations, and schema version remain in place, so paired ESP32 devices do not need to be paired again.

1. SSH into the Pi and stop every database reader and writer:

   ```bash
   sudo systemctl stop weather-digest.timer weather-alarm.timer weather-digest.service weather-alarm.service weather-web.service weather-acquisition.service
   cd ~/embedded/projects/weather-station/python
   ```

2. Make a consistent SQLite backup using the configured database path. The file is created beside the database with a UTC timestamp:

   ```bash
   .venv-acquisition/bin/python - <<'PY'
   import sqlite3
   from datetime import datetime, timezone
   from weather_station.shared.settings import database_path

   path = database_path().resolve()
   backup = path.with_name(f"{path.name}.backup-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}")
   source = sqlite3.connect(path)
   destination = sqlite3.connect(backup)
   try:
       source.backup(destination)
   finally:
       destination.close()
       source.close()
   print(f"Backup: {backup}")
   PY
   ```

3. Delete measurement rows and reset alarm transition state:

   ```bash
   .venv-acquisition/bin/python - <<'PY'
   import sqlite3
   from weather_station.shared.settings import database_path

   path = database_path().resolve()
   with sqlite3.connect(path) as connection:
       connection.execute("DELETE FROM measurements")
       connection.commit()
       connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
   (path.parent / "alarm-state.json").unlink(missing_ok=True)
   print(f"Cleared readings in {path}; device and sensor registrations were kept.")
   PY
   ```

4. Start acquisition first, then the web app and the timers you normally use:

   ```bash
   sudo systemctl start weather-acquisition.service
   sudo systemctl start weather-web.service
   sudo systemctl start weather-alarm.timer weather-digest.timer
   ```

The alarm timer may send a stale alert while sensors begin reporting again. If a timer was intentionally disabled before the reset, leave it disabled rather than starting it here.

## Reset all readings and remote registrations

Use this only when intentionally starting over. It keeps the database schema and the Raspberry Pi's local device record, but removes every sensor row and every remote device registration. Acquisition re-registers local sensors from `config.json` when it starts; remote ESP32 devices must be paired again.

Stop the same timers and services and make the SQLite backup above first. Then run:

```bash
.venv-acquisition/bin/python - <<'PY'
import sqlite3
from weather_station.shared.settings import database_path

path = database_path().resolve()
with sqlite3.connect(path) as connection:
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DELETE FROM measurements")
    connection.execute("DELETE FROM sensors")
    connection.execute("DELETE FROM devices WHERE device_id <> 'local:rpi-station'")
    connection.commit()
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
(path.parent / "alarm-state.json").unlink(missing_ok=True)
print(f"Reset readings and remote registrations in {path}.")
PY
```

Start `weather-acquisition.service` first and verify it succeeds before starting `weather-web.service`. Re-pair each ESP32 through the documented pairing flow; its stored device credential and Pi-assigned sensor IDs no longer match a registered device.

## Deployment does not reset data

`./deploy.sh` never clears readings, sensor registrations, device credentials, or locations. It backs up SQLite temporarily while switching application versions and restores it if deployment fails; successful deploys retain the existing database unchanged apart from normal application migrations and new measurements.
