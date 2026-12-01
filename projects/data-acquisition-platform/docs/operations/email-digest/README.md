# Email Digest

`data-acquisition-digest.timer` runs `data-acquisition-digest.service` every day at 07:00. The service sends one email, then exits. For each enabled instrument it lists the latest observation, the 24-hour minimum and maximum, the change since the same time yesterday, and 7-day daily minimums and maximums. Instrument headings include their registered location and ID; instruments on disabled remote nodes are omitted. It reads `email` settings from `config.json` and `SMTP_USER` and `SMTP_PASSWORD` from `.env`, both in `projects/data-acquisition-platform/python`.

Temperature readings use `display.temperature_unit` as the primary unit. When the setting is Celsius, the digest also shows Fahrenheit in parentheses; when it is Fahrenheit, it also shows Celsius. Other properties keep their normal units and do not show an alternate scale.

```text
Latest: 20.0 °C (68.0 °F)
24 h (min/max): 10.0 / 30.0 °C (50.0 / 86.0 °F)
Daily (min/max)
2026-10-19: 5.0 / 18.0 °C (41.0 / 64.4 °F)
```

## Set up Gmail

The digest connects to Gmail with implicit TLS on port 465 and signs in with an app password. An app password is a 16-character secret Google generates for one device. It isn't the account password and can be revoked on its own, but it grants access to the whole mailbox. Use a Gmail account dedicated to the station so the Pi holds no access to a personal mailbox.

1. Turn on 2-Step Verification for the account at `https://myaccount.google.com/security`. Google doesn't offer app passwords until it's on.
2. Open `https://myaccount.google.com/apppasswords`, enter an app name such as the Pi's hostname, and create the password. Google shows it once.
3. On the Pi, set the credentials in `.env`, with the app password's spaces removed:

   ```
   SMTP_USER=<gmail address>
   SMTP_PASSWORD=<app password>
   ```

4. Set the server and recipients in `config.json`:

   ```json
   "email": {
     "smtp_host": "smtp.gmail.com",
     "smtp_port": 465,
     "recipients": ["<recipient>"]
   }
   ```

5. Restrict the file to its owner:

   ```bash
   chmod 600 .env
   ```

`email.recipients` takes any address on any provider. List several as separate strings. The digest goes to every recipient and each sees the others. To revoke the Pi's access, delete its app password on the same page.

Providers that accept only STARTTLS on port 587 don't work, because the digest uses implicit TLS.

## Check the SMTP settings

Run these from `projects/data-acquisition-platform/python`. The default check logs in and quits. It sends nothing.

```bash
.venv/bin/python -m data_acquisition.notifications.smtp_check
```

Each run ends with one line and exits 0 on success or 1 on failure:

- `Logged in to <host>:<port> as <user>`: the server accepted `SMTP_USER` and `SMTP_PASSWORD`.
- `Authentication failed. Check SMTP_USER and SMTP_PASSWORD.`: the address or app password is wrong, or the app password was revoked.
- `Could not connect or timed out: <host>:<port>`: the Pi can't reach the server, or the host or port is wrong.
- `TLS error with <host>:<port>`: the server doesn't accept implicit TLS on that port. Use port 465.
- `Configuration error: <detail>`: a key in `config.json` or a variable in `.env` is missing or invalid. The detail names it.
- `SMTP error: <detail>`: the server refused or ended the session.

Add `--send` to deliver one test email to every entry in `email.recipients`:

```bash
.venv/bin/python -m data_acquisition.notifications.smtp_check --send
```

On success the command prints `Sent a test email to <n> recipients`, or `1 recipient` for one address. The subject is `Data acquisition platform test email`. The body names the Pi's hostname.

## Turn the digest off or on

systemd decides whether the digest runs. The notifications package has no on/off setting of its own.

```bash
sudo systemctl disable --now data-acquisition-digest.timer
sudo systemctl enable --now data-acquisition-digest.timer
```

`deploy.sh` enables the timer.

## Send one now

```bash
sudo systemctl start data-acquisition-digest.service
sudo journalctl -u data-acquisition-digest.service -n 20 --no-pager
```

## Without SMTP settings

The digest needs `email.smtp_host` and `email.recipients` in `config.json`, and `SMTP_USER` and `SMTP_PASSWORD` in `.env`. If they're missing or still hold the example placeholders, each run fails and the unit shows `failed`. Acquisition and web services don't read SMTP settings and keep running. Turn the timer off until the settings are filled in. See [Troubleshooting](../troubleshooting/README.md#digest-email-fails).
