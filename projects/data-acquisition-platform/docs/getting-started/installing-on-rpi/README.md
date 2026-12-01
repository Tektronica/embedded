# Install on Raspberry Pi

Use this guide for a first install on a Pi prepared as described in [Set up Raspberry Pi](../setting-up-rpi/README.md). For a Pi that already has data or services, use [Upgrade an existing installation](../upgrading-existing-installation/README.md).

## 1. Authenticate with GitHub

The repository is private. The Pi reads it over SSH with a read-only deploy key scoped to this repository. Don't add the Pi's key to a GitHub account, which grants write access to every repository the account can reach.

On the Pi, generate a key without a passphrase so `deploy.sh` runs without a prompt:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub
```

On GitHub, open the repository's Settings > Deploy keys > Add deploy key, paste the public key, and leave "Allow write access" off. Then check the connection from the Pi:

```bash
ssh -T git@github.com
```

GitHub replies with a greeting naming the repository. A deploy key works for one repository only.

## 2. Clone the project

Clone only the data acquisition platform folder. The rest of the repository isn't needed on the Pi.

```bash
git clone --filter=blob:none --sparse git@github.com:Tektronica/embedded.git ~/embedded
git -C ~/embedded sparse-checkout set projects/data-acquisition-platform
```

## 3. Configure

```bash
cd ~/embedded/projects/data-acquisition-platform/python
cp -n .env.example .env
cp -n config.example.json config.json
```

Edit `.env` to add SMTP credentials and set `WEB_ADMIN_USERNAME`, `WEB_ADMIN_PASSWORD`, and `WEB_SESSION_SECRET` for dashboard access. Edit `config.json` to set `email.recipients` and add attached instruments under `acquisition.local_instruments`. `./init.sh` creates both files when they are missing, so this step also happens on the first deploy. See [Configure local instruments](../../hardware-configuration/sensor-configuration/README.md).

## 4. Deploy

From `projects/data-acquisition-platform/python`, as the user the services run as:

```bash
./deploy.sh
```

`deploy.sh` first checks for a clean checkout and working systemd/sudo access, then pulls with `git pull --ff-only`. It builds one versioned runtime environment containing all service packages while existing services continue running. It then backs up SQLite, stops services and timers, switches the stable `.venv` link, installs the systemd units, and starts acquisition before the web service.

The script verifies that acquisition and web remain active. If staging or preflight fails, the current services are not stopped; if activation fails, it attempts to restore the previous environment, systemd files and enabled/running states, and database. A copy of the failed-deployment database is retained beside SQLite if rollback needs to restore the pre-deploy copy. Versioned environments remain under `python/.deploy/releases/`.

The digest and alarm timers are enabled on deployment. The startup notification unit is enabled without being started. The 2 minute clock-sync timeout is installed for `systemd-time-wait-sync.service`.

The units in `deploy/` use `pi` and `/home/pi/embedded` as placeholders. `deploy.sh` replaces both, so any username and checkout location work. Each deployment removes retired unit files and installs only the `data-acquisition-*` services and timers.

The enabled services and timers start at boot without a login session. Acquisition and web use systemd restart-on-failure behavior. A network outage does not reboot the Pi: local acquisition can continue, and remote ESP32 nodes reconnect when the network returns.

## Update

Run `./deploy.sh` again. It refuses to pull if the repository has tracked or untracked local changes; `.env` and `config.json` are ignored and remain in place. The database is never cleared by deploy, and remote node credentials and instrument registrations remain in SQLite.

There is a brief acquisition interruption while services switch. Local sampling pauses and remote ESP32 nodes may retry observations; deployment does not change their enrollment, credentials, or Pi-assigned instrument IDs.

Normal updates constrain packages to the currently installed environment versions and record the resolved versions with each release. To intentionally refresh dependency versions within the package ranges declared by the project, run `./deploy.sh --refresh-dependencies`.

## Check

```bash
systemctl status data-acquisition.service data-acquisition-web.service data-acquisition-digest.timer data-acquisition-alarm.timer
journalctl -u data-acquisition.service -f
```

The dashboard's **Operations** link opens the read-only `/operations` page for node/instrument activity and systemd status. See [Troubleshooting](../../operations/troubleshooting/README.md) when a service doesn't start, and [Back up and restore](../../operations/backup-and-restore/README.md) for safe database reset instructions.
