# Data Acquisition Platform

A Raspberry Pi hub for collecting and serving data from local devices and remote nodes. Acquisition validates and stores observations in SQLite; the responsive dashboard and scheduled notifications consume persisted data through the shared read layer. The initial adapters demonstrate environmental sensors and ESP32 telemetry, while the platform-facing Python packages and dashboard use application-neutral terminology.

## Platform boundaries

The domain vocabulary is **node → device → stream → observation**: a node is an acquisition endpoint, a device is a physical source, a stream is a logical channel, and an observation is a timestamped value. Acquisition is the only writer; the dashboard and notifications read through the shared database layer. Local and remote sources enter through the same acquisition and persistence path.

SQLite schema v6 stores nodes, devices, streams, typed observations, events, and artifact references. Acquisition writes records through `SQLiteRecordWriter`; web and notifications read through `SQLiteRecordReader`. The web app has a separate, authenticated `SQLiteConfigurationWriter` limited to node/device display names and locations. Event payloads are versioned JSON; artifacts point to externally stored files rather than putting binary data in SQLite. `observed_at` and `received_at` are distinct so delayed/offline acquisition remains representable. Existing history is migrated in place, and read/write access stays behind the shared database layer.

The generic record models and read/write protocols live in [`records.py`](python/shared/src/data_acquisition/shared/records.py) and [`contracts.py`](python/shared/src/data_acquisition/shared/contracts.py); the SQLite schema is in [`schema.sql`](python/shared/src/data_acquisition/shared/db/schema.sql). The current sensor catalog, dashboard, notification rules, and ESP32 HTTP payload demonstrate numeric environmental observations. A new device family can define streams and persist JSON observations, events, or artifact references through the shared writer; adding a concrete camera/LiDAR transport and application-specific presentation remains a separate integration. systemd units use the `data-acquisition-*` namespace.

## Getting started

- [Set up Raspberry Pi](docs/getting-started/setting-up-rpi/README.md)
- [Install on Raspberry Pi](docs/getting-started/installing-on-rpi/README.md)
- [Develop on Raspberry Pi](docs/getting-started/developing-on-rpi/README.md)
- [Set up Python environments](docs/getting-started/setting-up-env/README.md)
- [Set up the web server](docs/getting-started/setting-up-web-server/README.md)
- [Upgrade an existing installation](docs/getting-started/upgrading-existing-installation/README.md)

## Device configuration

- [Choose device adapters](docs/hardware-configuration/sensor-selection/README.md)
- [Configure devices](docs/hardware-configuration/sensor-configuration/README.md)
- [Wire the AM2302 example](docs/hardware-configuration/wiring/README.md)

## ESP32 node example

The PlatformIO client firmware and its host-side tests are in [fw/](fw/README.md). The Pi-side
pairing and telemetry API are documented in [Remote ESP32 nodes](docs/hardware-configuration/remote-sensors/README.md).

## Operations

- [Alarms](docs/operations/alarms/README.md)
- [Back up and restore](docs/operations/backup-and-restore/README.md)
- [Email digest](docs/operations/email-digest/README.md)
- [Startup email](docs/operations/startup-email/README.md)
- [Troubleshoot services and sensors](docs/operations/troubleshooting/README.md)

The default configuration enables no devices and contains no application-specific alarms. Configure devices explicitly in `config.json`; the AM2302 and ESP32 node are examples, not platform requirements. The AM2302 reference datasheet is in [docs/datasheets](docs/datasheets/AM2302-EN.pdf).
