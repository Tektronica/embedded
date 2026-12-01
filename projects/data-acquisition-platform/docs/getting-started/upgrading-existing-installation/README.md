# Update an Existing Installation

Before deploying, make an off-device backup of `.env`, `config.json`, and the configured SQLite database. See [Back up and restore](../../operations/backup-and-restore/README.md) for a consistent SQLite copy.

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
curl -fsS -o /dev/null -w 'overview HTTP %{http_code}\n' http://127.0.0.1:5000/
sudo journalctl -b -u data-acquisition.service -u data-acquisition-web.service --no-pager | tail -60
```

Confirm acquisition and web are active and records continue to arrive. Then reboot and repeat the checks to verify startup supervision.
