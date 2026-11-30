# Upgrade Existing Installation

Use this guide when the Pi already has `.env`, SQLite data, or systemd services. Don't replace `.env` with the example: it may contain SMTP credentials or the station pairing secret.

## 1. Back up state

Back up the database while the services are stopped. Keep a copy off the Pi as well if the history matters:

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

## 3. Deploy

Run from `projects/weather-station/python`, as the user the services run as:

```bash
./deploy.sh
```

`deploy.sh` now stages versioned environments before stopping anything. It captures the current installed package versions as constraints, switches the stable `.venv-*` links only after staging succeeds, and automatically attempts rollback if the new services fail to start. Existing SQLite data is backed up during activation and is never cleared on deploy. The old `weather-sensors.service` is removed only after the new services pass their active checks.

The script enables `weather-boot.service` without starting it and installs the clock-sync wait. See [Install on Raspberry Pi](../installing-on-rpi/README.md#4-deploy) for the deployment details and dependency refresh option.

## Database compatibility

The acquisition writer migrates version 1 and version 2 databases to the current schema. Existing local sensors are associated with the Raspberry Pi device; legacy remote credentials move to device records, with each existing remote sensor preserved as a one-sensor device. Sensor IDs, measurement rows, credential hashes, enabled status, and last-seen timestamps are preserved. Keep the backup until the dashboard and digest have been checked.

## Roll back

When activation fails, `deploy.sh` attempts rollback automatically. It preserves any database created by the failed version as `*.failed-deploy-*` before restoring the pre-deploy database; inspect that copy before retrying if any readings may have arrived during the failed activation. Keep the `.env`, configuration and off-device database backups until the dashboard and digest have been checked.

The release directories under `python/.deploy/releases/` are local and ignored by Git. Do not remove the current release; older releases can be deleted after a later deployment is verified and its rollback window is no longer needed.

To clear readings intentionally, use the [safe reset procedure](../../operations/backup-and-restore/README.md#clear-measurement-history-but-keep-sensor-registrations). Deploy never performs a reset.
