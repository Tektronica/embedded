# Upgrade Existing Installation

Use this guide when the Pi already has `.env`, SQLite data, or systemd services. Don't replace `.env` with the example: it may contain SMTP credentials or the node pairing secret.

## 1. Back up state

Before the first update that renames the project directory, back up the database while services are stopped. Keep an off-Pi copy if the history matters:

```bash
sudo systemctl stop weather-digest.timer weather-alarm.timer weather-digest.service weather-alarm.service weather-web.service weather-acquisition.service weather-sensors.service
cd projects/weather-station/python
cp .env .env.backup
cp instance/weather.sqlite3 instance/weather.sqlite3.backup
cp sensors.toml sensors.toml.backup
```

The `.env` and database backups stay local and are ignored by Git. Keep a copy off the Pi as well if the database matters.

## 2. Update configuration

Compare the current `.env` with `.env.example` manually. Keep `SMTP_USER` and `SMTP_PASSWORD`, and keep `WEATHER_SENSOR_PAIRING_TOKEN` if you intend to pair additional ESP32 devices. Paired device credentials are held by the device and stored as hashes in SQLite. The old application settings move to `config.json`, described below. `cp -n .env.example .env` will not update an existing file.

### Move to config.json

Settings that were in `.env` and `sensors.toml` now live in `config.json`. Do this once on an existing Pi:

1. Create the file from the template: `cp -n config.example.json config.json`.
2. Replace the example entry in `sensors.devices` with the `[[sensor]]` blocks from `sensors.toml`. Each block becomes one JSON object with the same `id`, `model`, and options. Write I²C addresses in decimal, so `0x76` becomes `118`. See [Configure sensors](../../hardware-configuration/sensor-configuration/README.md).
3. Move `SMTP_HOST` and `SMTP_PORT` to `email.smtp_host` and `email.smtp_port`. Move `EMAIL_TO` to `email.recipients` as a list, one string per address.
4. Move `DATABASE_PATH`, `INTERVAL_SECONDS`, `RETENTION_DAYS`, and `STALE_AFTER_MINUTES` to `storage.database_path`, `sensors.interval_seconds`, `sensors.retention_days`, and `status.stale_after_minutes`. Skip any key that still has its default.
5. Delete the moved keys, `SENSORS_CONFIG`, and the obsolete `GPIO_PIN` and `SENSOR_ID` from `.env`. Keep `SMTP_USER`, `SMTP_PASSWORD`, and `WEATHER_SENSOR_PAIRING_TOKEN` only if you still need to pair devices.
6. Delete `sensors.toml` after checking that no local calibration was missed. Don't overwrite local calibrations without comparing them first.

## 3. Migrate the project directory

The project is moving from `projects/weather-station` to `projects/data-acquisition-platform`. A sparse checkout that selects only the old path would otherwise omit the new files, so expand its selection before updating:

```bash
git -C ~/embedded sparse-checkout set projects/weather-station projects/data-acquisition-platform
git -C ~/embedded pull --ff-only
```

The updated `deploy.sh` copies the old `.env` and `config.json` only when the new path does not already contain them. It stops services before copying the SQLite database with SQLite's backup API. The old files are left untouched. If both old and new copies exist but differ, deployment stops and asks for manual resolution rather than overwriting either copy.

Do not run the old `deploy.sh` after pulling the directory rename. Run the new script from its new path:

```bash
cd ~/embedded/projects/data-acquisition-platform/python
./deploy.sh
```

Keep the old directory's ignored `.env`, configuration, database, and virtual environment until the new services and data are verified. Then update the sparse checkout to the new path only:

```bash
git -C ~/embedded sparse-checkout set projects/data-acquisition-platform
```

## 4. Deploy

For later updates, run from `projects/data-acquisition-platform/python`, as the user the services run as:

```bash
./deploy.sh
```

`deploy.sh` stages one versioned environment containing all service packages before stopping anything. During migration from the old three-environment layout, it combines the installed package versions as constraints; if those versions conflict, staging fails while the current services keep running. Retry with `./deploy.sh --refresh-dependencies` to resolve the combined environment from the declared package ranges. After staging succeeds, deployment switches the stable `.venv` link and automatically attempts rollback if the new services fail to start. Existing SQLite data is backed up during activation and is never cleared on deploy. The old `weather-sensors.service` is removed only after the new services pass their active checks.

The script enables `weather-boot.service` without starting it and installs the clock-sync wait. See [Install on Raspberry Pi](../installing-on-rpi/README.md#4-deploy) for the deployment details and dependency refresh option.

## Verify deployment and reboot

Before deploying, make sure `git status --short` is empty, note the current commit, and keep an off-Pi database backup. Use the [backup guide](../../operations/backup-and-restore/README.md) for a consistent copy; don't share `.env`, `config.json`, or the database backup.

Run the normal `./deploy.sh` first, without `--refresh-dependencies`. On success, check the services and local health endpoint:

```bash
sudo systemctl --no-pager --full status weather-acquisition.service weather-web.service weather-digest.timer weather-alarm.timer
curl -fsS -o /dev/null -w 'health HTTP %{http_code}\n' http://127.0.0.1:5000/health
sudo journalctl -b -u weather-acquisition.service -u weather-web.service --no-pager | tail -60
```

Confirm acquisition and web are active, `/health` returns HTTP 200, sensor registrations and remote assignments remain, and local readings resume after a sampling interval. A missing or disconnected sensor can correctly show as stale; don't reset the database to clear that status. Compare timer enabled states with their pre-deploy state because deploy preserves intentionally disabled timers.

Then run `sudo reboot`, reconnect, and repeat the service, health-endpoint, and sensor checks. This verifies systemd startup after an OS reboot; don't unplug a running Pi to test power recovery. The dashboard is at `http://<hostname>.local:5000`, with the read-only health view at `/health`.

Do not deliberately cause an activation failure on the only live Pi just to exercise rollback. Deploy attempts rollback automatically on a real activation failure; test forced rollback separately on a spare Pi or cloned SD card.

## Database compatibility

The acquisition writer migrates schema versions 1 through 3 to the current schema. Existing local sensors are associated with the Raspberry Pi node; legacy remote credentials move to node records, with each existing remote sensor preserved as a one-sensor device. Sensor IDs, measurement rows, credential hashes, enabled status, locations, and activity timestamps are preserved. Keep the backup until the dashboard and notifications have been checked.

## Roll back

When activation fails, `deploy.sh` attempts rollback automatically. It preserves any database created by the failed version as `*.failed-deploy-*` before restoring the pre-deploy database; inspect that copy before retrying if any readings may have arrived during the failed activation. Keep the `.env`, configuration and off-device database backups until the dashboard and digest have been checked.

The release directories under `python/.deploy/releases/` are local and ignored by Git. The active `.venv` symlink points into the current release; do not remove that target. Older release directories can be deleted after a later deployment is verified and their rollback window is no longer needed. Releases created by the previous layout contain three environments, while new releases contain one.

To clear readings intentionally, use the [safe reset procedure](../../operations/backup-and-restore/README.md#clear-measurement-history-but-keep-sensor-registrations). Deploy never performs a reset.
