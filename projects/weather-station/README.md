# Weather Station

A Raspberry Pi weather station with a sensor acquisition service, SQLite history, a local Flask dashboard, and scheduled email notifications. Local sensors are polled on the Pi; configured ESP32 sensors push readings to the same acquisition service. The web and notification services read the database independently.

## Getting started

- [Set up Raspberry Pi](docs/getting-started/setting-up-rpi/README.md)
- [Install on Raspberry Pi](docs/getting-started/installing-on-rpi/README.md)
- [Develop on Raspberry Pi](docs/getting-started/developing-on-rpi/README.md)
- [Set up Python environments](docs/getting-started/setting-up-env/README.md)
- [Set up the web server](docs/getting-started/setting-up-web-server/README.md)
- [Upgrade an existing installation](docs/getting-started/upgrading-existing-installation/README.md)

## Hardware configuration

- [Choose sensors](docs/hardware-configuration/sensor-selection/README.md)
- [Configure sensors](docs/hardware-configuration/sensor-configuration/README.md)
- [Wire the AM2302](docs/hardware-configuration/wiring/README.md)

## Remote ESP32 firmware

The PlatformIO client firmware and its host-side tests are in [fw/](fw/README.md). The Pi-side
pairing and telemetry API are documented in [Remote ESP32 sensors](docs/hardware-configuration/remote-sensors/README.md).

## Operations

- [Alarms](docs/operations/alarms/README.md)
- [Back up and restore](docs/operations/backup-and-restore/README.md)
- [Email digest](docs/operations/email-digest/README.md)
- [Startup email](docs/operations/startup-email/README.md)
- [Troubleshoot services and sensors](docs/operations/troubleshooting/README.md)

The AM2302 reference datasheet is in [docs/datasheets](docs/datasheets/AM2302-EN.pdf). The shipped `config.example.json` enables the AM2302; other local adapters need their hardware connected and configured before use. See [Remote ESP32 sensors](docs/hardware-configuration/remote-sensors/README.md) for network ingestion.
