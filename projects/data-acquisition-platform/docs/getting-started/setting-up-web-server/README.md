# Set Up Web Server

The web package reads observations and records from the acquisition database. Dashboard access requires the operator credentials in `.env`; node/instrument display names and locations are editable after login, protected by CSRF tokens. Metadata writes use a restricted configuration writer; observations remain acquisition-owned.

## Dashboard configuration

Set `WEB_ADMIN_USERNAME`, `WEB_ADMIN_PASSWORD`, and `WEB_SESSION_SECRET` in `.env`. All three are required; without them, dashboard and API access is unavailable. No default username or password is provided. The overview allows an operator to change a node or instrument display name and location. Clearing the name restores the immutable system ID as the visible fallback; clearing the location restores `unassigned`.

The dashboard uses HTTP by default. Keep it on a trusted local network and never forward port 5000 to the internet. Passwords and session cookies are not encrypted over HTTP. For remote access, place the app behind an HTTPS reverse proxy and set `WEB_COOKIE_SECURE=true`; do not expose the Waitress port directly.

## Operations

Open the dashboard at `http://<hostname>.local:5000` and select **Operations** in the primary navigation. The page shows nodes, instruments, observation freshness, and systemd services and timers. Instrument and node metadata can be edited in the dashboard; service control and other configuration remain CLI/SSH operations. The web app exposes no observation write endpoints.

## Run manually

From `projects/data-acquisition-platform/python`, with `.venv` installed:

```bash
.venv/bin/waitress-serve --call --host=0.0.0.0 --port=5000 data_acquisition.web.app:create_app
```

Open `http://127.0.0.1:5000` on the Pi, or see [Access on the local network](#access-on-the-local-network) for other devices.

## Install as a service

`deploy.sh` installs this unit with the others. See [Install on Raspberry Pi](../installing-on-rpi/README.md). To install it alone, copy `deploy/data-acquisition-web.service` to `/etc/systemd/system/`, update `User`, `WorkingDirectory`, and `ExecStart` if the checkout isn't at `/home/pi/embedded`, then reload and start it:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now data-acquisition-web.service
sudo systemctl status data-acquisition-web.service
```

The acquisition service should be started first on a new installation so it can create the database. After that, the web service can run independently of acquisition; it continues to serve stored history while acquisition is stopped. It returns a structured 503 if the database doesn't exist or has an unsupported schema version. See [Troubleshooting](../../operations/troubleshooting/README.md).

## Units

The dashboard shows temperature in °C or °F. The toggle in the top bar switches between them.

- The choice is saved in a `unit` cookie for a year. Each browser keeps its own choice.
- Without a cookie, the dashboard uses `display.temperature_unit` from `config.json`. It defaults to `"celsius"`.
- `?unit=c` or `?unit=f` in the URL overrides the cookie and sets it. Any other value is ignored.
- Storage and `/api/*` responses stay in SI units (kelvin for temperature) whatever the choice.

## Access on the local network

The dashboard listens on port 5000 on every interface, so any device on the same network as the Pi can open it:

```
http://<hostname>.local:5000
```

Some Android browsers don't resolve `.local` names. Use the Pi's IP address instead, which `hostname -I` prints on the Pi. Reserve that address for the Pi in the router's DHCP settings so the URL doesn't change.

Dashboard reading and metadata editing both require login. Away from the local network, rely on the [email digest](../../operations/email-digest/README.md). Never forward port 5000 on the router: that publishes the dashboard without transport encryption.
