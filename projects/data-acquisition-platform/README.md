# Data Acquisition Platform

A Raspberry Pi hub for collecting and serving data from local and remote instruments. Acquisition validates and stores observations in SQLite; the responsive dashboard and scheduled notifications consume persisted data through the shared read layer. The initial adapters demonstrate environmental sensors and ESP32 telemetry, while the platform-facing Python packages and dashboard use application-neutral terminology.

## Domain model and ownership

The domain vocabulary is **node → instrument → stream → observation**: a node is an acquisition endpoint, an instrument is a source of measurements, a stream is a logical channel, and an observation is a timestamped value. A node may be a local Raspberry Pi or a remote ESP32. An instrument may be physically attached to the Pi or connected to a remote node; both are registered and persisted through the same acquisition path.

Acquisition owns collection, remote ingestion, registration, and observation writes. The web app and notifications use the shared database read layer; authenticated dashboard operators can update node/instrument display names and locations through a restricted configuration writer. Acquisition also runs the versioned SQLite migrations, preserving existing history. `observed_at` and `received_at` are distinct so delayed/offline observations remain representable.

The generic record models and read/write protocols live in [`records.py`](python/shared/src/data_acquisition/shared/records.py) and [`contracts.py`](python/shared/src/data_acquisition/shared/contracts.py); the current SQLite schema is in [`schema.sql`](python/shared/src/data_acquisition/shared/db/schema.sql) (schema version 8). Stream profiles and physical adapters are acquisition concerns; the shared package owns persistence contracts and database access. The current catalog, dashboard, notification rules, and ESP32 HTTP payload demonstrate numeric environmental observations. The record model also supports string, boolean, and JSON stream values, events, and artifact references.

## Getting started

- [Set up Raspberry Pi](docs/getting-started/setting-up-rpi/README.md)
- [Install on Raspberry Pi](docs/getting-started/installing-on-rpi/README.md)
- [Develop on Raspberry Pi](docs/getting-started/developing-on-rpi/README.md)
- [Set up Python environments](docs/getting-started/setting-up-env/README.md)
- [Set up the web server](docs/getting-started/setting-up-web-server/README.md)
- [Upgrade an existing installation](docs/getting-started/upgrading-existing-installation/README.md)

## Instrument configuration

- [Choose instrument adapters](docs/hardware-configuration/sensor-selection/README.md)
- [Configure local instruments](docs/hardware-configuration/sensor-configuration/README.md)
- [Wire the AM2302 example](docs/hardware-configuration/wiring/README.md)

## ESP32 node example

The PlatformIO client firmware and its host-side tests are in [fw/](fw/README.md). The Pi-side
enrollment and observation API are documented in [Remote ESP32 nodes](docs/hardware-configuration/remote-sensors/README.md).

## Dashboard

The authenticated overview shows node and instrument status with a trend chart for numeric
streams. Select a node/instrument stream, optionally compare it with another stream using the
same unit, and switch to a paginated table of aggregated samples. Choose a 24-hour, 7-day, or
30-day preset, or enter a custom date range; options are limited by configured `retention_days`
and the dashboard's 30-day maximum. The default range is 24 hours, with at most 1,440 buckets
per stream to preserve one-minute resolution over that range; wider date ranges aggregate more
readings into each bucket. The chart's horizontal axis fits the earliest and latest available
samples across the selected trend or comparison, with tick spacing chosen for that data span.
The chart only reads history; acquisition permanently deletes observations older than the
configured `retention_days` during scheduled pruning, so older history may no longer be available.

Status badges describe operational state: **Online**, **Offline**, **Disabled**, or **Awaiting
data**. Online/offline is based on recent node contact or instrument observations; Disabled is
the administrative enablement state. Remote nodes can be disabled with the registry CLI.

## Operations

- [Alarms](docs/operations/alarms/README.md)
- [Back up and restore](docs/operations/backup-and-restore/README.md)
- [Email digest](docs/operations/email-digest/README.md)
- [Startup email](docs/operations/startup-email/README.md)
- [Troubleshoot services and sensors](docs/operations/troubleshooting/README.md)

The configuration example includes one local AM2302 instrument and a temperature alarm; edit or remove them to match the attached hardware and alert thresholds. Its location and display name are intentionally unset, so the dashboard does not infer a physical location. The AM2302 and ESP32 node are examples, not platform requirements. The AM2302 reference datasheet is in [docs/datasheets](docs/datasheets/AM2302-EN.pdf).
