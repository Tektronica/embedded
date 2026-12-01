# Data Acquisition Platform

A Raspberry Pi hub for collecting and serving data from local devices and remote nodes. Acquisition validates and stores observations in SQLite; the responsive dashboard and scheduled notifications consume persisted data through the shared read layer. The initial adapters demonstrate environmental sensors and ESP32 telemetry, while the platform-facing Python packages and dashboard use application-neutral terminology.

## Platform boundaries

The intended domain vocabulary is **node → device → stream → observation**: a node is an acquisition endpoint, a device is a physical source, a stream is a logical channel, and an observation is a timestamped value. Acquisition is the only writer; the dashboard and notifications read through the shared database layer. Local and remote sources enter through the same acquisition and persistence path.

The current database and contracts still use legacy sensor/measurement names and support numeric observations. Event and artifact records, along with a first-class stream registry, are not implemented yet; they should be added as distinct record types rather than encoded as measurements. Existing property identifiers and `weather-*` systemd unit names remain stable for telemetry and installation compatibility. The neutral package and dashboard naming is a compatibility-preserving normalization step, not a claim that those future record types are already supported.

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
