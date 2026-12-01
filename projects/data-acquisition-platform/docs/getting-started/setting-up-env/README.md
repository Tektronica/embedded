# Set Up Python Environments

Run commands from `projects/data-acquisition-platform/python`. Runtime services share one environment so they use the same installed version of the shared package and deployment needs only one environment per release. The systemd units still run as separate processes; sharing an environment does not share process state.

`init.sh` rebuilds `.venv` and creates `.env` and `config.json` from their templates when they're missing. It uses `uv` when installed, which honors `.python-version`, and falls back to `python3 -m venv` with Python 3.12 or newer. Each run replaces `.venv`; use `services` for runtime dependencies or `dev` for editable packages and test tools. The script refuses to replace the deployment-managed `.venv` symlink. On an installed Pi, use `deploy.sh` rather than rebuilding the active environment directly.

```bash
./init.sh services                  # .venv, all runtime services
./init.sh dev                       # .venv, every package editable plus test dependencies
```

For a manual runtime setup instead:

```bash
python3 -m venv .venv

mkdir -p shared/build acquisition/build web/build notifications/build
.venv/bin/python -m pip install ./shared ./acquisition ./web ./notifications
```

For development, replace the runtime environment with one environment containing editable packages and test dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
mkdir -p shared/build acquisition/build web/build notifications/build
python -m pip install -r requirements-dev.txt
```

Development packages use editable installs; their metadata is written to each package's ignored `build/` directory, keeping `src/` limited to source files.

Copy the templates only when there isn't already a local file:

```bash
cp -n .env.example .env
cp -n config.example.json config.json
```

`.env` holds SMTP credentials and, while enrolling ESP32 nodes, the station-level `ACQUISITION_PAIRING_TOKEN`. Dashboard access requires all three of `WEB_ADMIN_USERNAME`, `WEB_ADMIN_PASSWORD`, and `WEB_SESSION_SECRET`; without them, dashboard and API routes return 503. The app accepts the username and password you choose, including weak values such as `admin`/`admin`, so choose unique credentials. The session secret must contain at least 32 characters. `WEB_COOKIE_SECURE=true` is only appropriate when HTTPS terminates in front of the web app. Acquisition stores hashes of remote-node credentials in SQLite; no node credentials belong in `.env`. Edit the file in a local editor and keep all credentials out of `config.json` and source control. `python-dotenv` loads `.env` from the service working directory; `.env.local` is not loaded automatically. See [the existing-installation upgrade guide](../upgrading-existing-installation/README.md) before replacing or modifying a populated `.env`.

`config.json` holds everything else. It is read from the working directory and ignored by Git. The supplied `config.example.json` is a complete example: it configures one local AM2302 instrument, its display name/location, and a Celsius temperature alarm. Replace or remove those example values if they don't match your hardware or alarm preferences.

| Key | Read by | Default if omitted |
| --- | --- | --- |
| `storage.database_path` | all three services | `instance/platform.sqlite3` |
| `acquisition.poll_interval_seconds` | acquisition | 60 |
| `acquisition.retention_days` | acquisition | 30 |
| `acquisition.local_instruments` | acquisition | empty list |
| `ingestion.host`, `ingestion.port` | acquisition | `0.0.0.0`, `8765` |
| `status.stale_after_minutes` | web, alarms | 5 |
| `display.temperature_unit` | web, digest, alarms | `"celsius"` (or `"fahrenheit"`) |
| `email.smtp_host`, `email.recipients` | notifications | required |
| `email.smtp_port` | notifications | 465 |
| `alarms` | alarms | empty list |

Unknown sections and keys stop the service at startup, so a typo is reported instead of ignored. `storage.database_path` is relative to the shared working directory. systemd units set that directory to the Python project root so acquisition, web, and notifications use the same SQLite file.

For ESP32 push observations, configure the remote node and ingestion listener as described in [Remote ESP32 nodes](../../hardware-configuration/remote-sensors/README.md).
