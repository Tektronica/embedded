# Back Up, Restore, and Reset

Stop the acquisition writer before copying the SQLite file so the backup is consistent. From the repository root:

```bash
sudo systemctl stop data-acquisition-digest.timer data-acquisition-alarm.timer data-acquisition-digest.service data-acquisition-alarm.service data-acquisition-web.service data-acquisition.service
cd projects/data-acquisition-platform/python
cp .env .env.backup
cp config.json config.json.backup
cp instance/platform.sqlite3 instance/platform.sqlite3.backup
```

The `cp` line assumes the default database location; for a custom `storage.database_path`, back up that configured file instead. Copy the backups off the Pi. `.env` contains credentials, so store it privately and never commit it. The SQLite database can contain months of observations and remote-node credentials.

To restore, stop acquisition, web, and the notification timers, copy the saved files back to their original locations, and start `data-acquisition.service` before `data-acquisition-web.service`, `data-acquisition-digest.timer`, and `data-acquisition-alarm.timer`.

## Clear observations but keep registrations

This removes observation records only. Event and artifact records, stream definitions, node credentials, instrument IDs, and locations remain in place.

1. SSH into the Pi and stop every database reader and writer:

   ```bash
   sudo systemctl stop data-acquisition-digest.timer data-acquisition-alarm.timer data-acquisition-digest.service data-acquisition-alarm.service data-acquisition-web.service data-acquisition.service
   cd ~/embedded/projects/data-acquisition-platform/python
   ```

2. Make a consistent SQLite backup using the configured database path. The file is created beside the database with a UTC timestamp:

   ```bash
   .venv/bin/python - <<'PY'
   import sqlite3
   from datetime import datetime, timezone
   from data_acquisition.shared.settings import database_path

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

3. Delete observations and reset alarm transition state:

   ```bash
   .venv/bin/python - <<'PY'
   import sqlite3
   from data_acquisition.shared.settings import database_path

   path = database_path().resolve()
   with sqlite3.connect(path) as connection:
       connection.execute("DELETE FROM observations")
       connection.commit()
       connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
   (path.parent / "alarm-state.json").unlink(missing_ok=True)
   print(f"Cleared observations in {path}; events, artifacts, and registrations were kept.")
   PY
   ```

4. Start acquisition first, then the web app and the timers you normally use:

   ```bash
   sudo systemctl start data-acquisition.service
   sudo systemctl start data-acquisition-web.service
   sudo systemctl start data-acquisition-alarm.timer data-acquisition-digest.timer
   ```

The alarm timer may send a stale alert if an instrument remains without fresh data after the reset. If a timer was intentionally disabled before the reset, leave it disabled rather than starting it here.

## Reset all readings and remote registrations

Use this only when intentionally starting over. It keeps the schema and the Raspberry Pi node and local instrument registrations, but removes all observations, events, artifacts, streams, and remote node/instrument registrations. Acquisition restores local stream definitions from `config.json` when it starts; remote ESP32 nodes must enroll again.

Stop the same timers and services and make the SQLite backup above first. Then run:

```bash
.venv/bin/python - <<'PY'
import sqlite3
from data_acquisition.shared.settings import database_path

path = database_path().resolve()
with sqlite3.connect(path) as connection:
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DELETE FROM observations")
    connection.execute("DELETE FROM events")
    connection.execute("DELETE FROM artifacts")
    connection.execute("DELETE FROM streams")
    connection.execute("DELETE FROM instruments WHERE node_id <> 'local:rpi-station'")
    connection.execute("DELETE FROM nodes WHERE node_id <> 'local:rpi-station'")
    connection.commit()
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
(path.parent / "alarm-state.json").unlink(missing_ok=True)
print(f"Reset observations and remote registrations in {path}.")
PY
```

Start `data-acquisition.service` first and verify it succeeds before starting `data-acquisition-web.service`. Re-enroll each ESP32 through the documented flow; its credential and instrument registrations no longer exist.

## Deployment does not reset data

`./deploy.sh` never clears observations, instrument registrations, node credentials, or locations. It backs up SQLite temporarily while switching application versions and restores it if deployment fails; successful deploys retain the existing database apart from normal migrations and new observations.
