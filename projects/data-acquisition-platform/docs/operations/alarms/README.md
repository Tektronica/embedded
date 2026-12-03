# Alarms

`data-acquisition-alarm.timer` runs `data-acquisition-alarm.service` every minute. Each run checks freshness for every enabled registered instrument, compares observations with any rules in `config.json`, and sends one email when something changed.

An alarm checks two things:

- A threshold: the latest value on one stream is above or below a limit.
- Staleness: an instrument has stopped reporting.

## Rules

Each entry in the top-level `alarms` list is one rule for one instrument and stream:

```json
"alarms": [
  { "instrument_id": "ambient-outdoor-01", "stream_key": "air-temperature", "above": 35.0, "below": 0.0, "hysteresis": 1.0 }
]
```

| Key | Meaning | Default |
| --- | --- | --- |
| `instrument_id` | Stable ID from the registry; local IDs are configured under `acquisition.local_instruments`, remote IDs are assigned during enrollment | required |
| `stream_key` | Stream key, such as `air-temperature` or `relative-humidity` | required |
| `above` | Alarm when the value passes this limit upward | none |
| `below` | Alarm when the value passes this limit downward | none |
| `hysteresis` | Distance back past a limit before the alarm clears | 0 |

Set `above`, `below`, or both. Limits and `hysteresis` use the default display units: °C for temperature, hPa for pressure. They stay in °C when `display.temperature_unit` is `"fahrenheit"`. Each instrument and stream pair can appear once. When both limits are set, `above` minus `below` must exceed twice `hysteresis`. An invalid rule stops the run and the unit shows `failed`.

Use `"alarms": []` when no threshold rules are needed. This does not disable stale-instrument alerts; those still apply to every enabled registered instrument while the alarm timer is active. Each instrument sends one alert when it first becomes stale. It is silently re-armed when fresh data resumes, so a later outage can send one new alert; recovery does not send an email.

## Hysteresis

The alarm triggers when the value passes a limit and clears only after the value moves `hysteresis` back. In between, the alarm keeps its state. This stops a reading that hovers around a limit from sending an email every minute.

With `above` at 35.0 and `hysteresis` at 1.0:

| Reading | State | Email |
| --- | --- | --- |
| 34.9 | normal | none |
| 35.1 | above | "above 35.0" |
| 34.5 | above | none |
| 34.0 | above | none |
| 33.9 | normal | "back below 34.0" |

`below` works the same way in reverse. With `below` at 0.0 and `hysteresis` at 1.0, the alarm triggers under 0.0 and clears over 1.0. A first run that finds a value already past a limit triggers.

## Stale instruments

Every enabled registered instrument is checked for staleness, even if it has no threshold rule. An instrument is stale when its newest observation is older than `status.stale_after_minutes`, or when the database has no observations for it. Disabled remote nodes are excluded; an ID referenced by an alarm rule but not registered still counts as stale. The dashboard uses the same freshness interval.

The email goes out once when an instrument turns stale and once when it reports again. Registered instrument alerts include the configured location and instrument ID. While the instrument is stale, its threshold alarms keep their state and are not checked against old data.

## Emails

One run sends at most one email. It lists every change found in that run, one line per change, and sends nothing when nothing changed. The subject is `Data acquisition platform alarm`, with the event count added when there is more than one, such as `Data acquisition platform alarm: 2 events`. Times use the Pi's local time zone.

```
ambient-outdoor-01 temperature above 35.0 °C: now 36.2 °C (2026-10-21 14:03 EST)
Temperature and humidity at greenhouse [ambient-outdoor-01] stale: no observation since 2026-10-21 13:40 EST
```

Alarm and digest emails follow `display.temperature_unit` from `config.json` and ignore the dashboard toggle. With `"fahrenheit"`, the numbers and units in the email are converted. Comparisons against the limits still run in °C, so the email shows the limit converted too:

```
ambient-outdoor-01 temperature above 95.0 °F: now 97.2 °F (2026-10-21 14:03 EST)
```

Emails go to `email.recipients` through the same account as the [digest](../email-digest/README.md). If sending fails, the run logs the error and exits with a failure. It keeps the old state, so the next run finds the same changes and tries again.

A run with nothing to report needs no SMTP settings. `SMTP_USER`, `SMTP_PASSWORD`, `email.smtp_host`, and `email.recipients` are read only when an email must go out. A configured instrument with no observations will create a stale event, even when `alarms` is empty, so configure email or disable the alarm timer if those notifications are not wanted.

## State

The alarm state is saved in `alarm-state.json`, in the same folder as the database (`instance/` by default). It records which limits are active and which instruments are stale. Deleting the file resets the alarms, and the next run triggers again for anything still past a limit. A missing or unreadable file is treated as empty and logged as a warning. State for rules removed from `config.json` is dropped on the next run.

## Turn alarms off or on

systemd decides whether alarms run. The notifications package has no on/off setting of its own.

```bash
sudo systemctl disable --now data-acquisition-alarm.timer
sudo systemctl enable --now data-acquisition-alarm.timer
```

`deploy.sh` enables the timer.

## Run one check now

```bash
sudo systemctl start data-acquisition-alarm.service
sudo journalctl -u data-acquisition-alarm.service -n 20 --no-pager
```
