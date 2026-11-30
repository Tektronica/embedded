import argparse

from weather_station.acquisition.settings import AcquisitionSettings
from weather_station.shared.db.sqlite_writer import SQLiteMeasurementWriter


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage paired remote weather sensors")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list paired remote sensors")
    revoke = commands.add_parser("revoke", help="disable a remote sensor credential")
    revoke.add_argument("sensor_id")
    arguments = parser.parse_args()

    writer = SQLiteMeasurementWriter(AcquisitionSettings.from_config().database_path)
    if arguments.command == "list":
        sensors = writer.list_remote_sensors()
        if not sensors:
            print("No remote sensors are paired.")
            return
        for sensor_id, sensor_type, enabled, last_seen_at in sensors:
            state = "enabled" if enabled else "disabled"
            print(f"{sensor_id}\t{sensor_type}\t{state}\t{last_seen_at or 'never'}")
        return

    if not writer.revoke_remote_sensor(arguments.sensor_id):
        parser.error(f"Remote sensor {arguments.sensor_id!r} is not enabled or is unknown")
    print(f"Revoked remote sensor {arguments.sensor_id!r}")


if __name__ == "__main__":
    main()
