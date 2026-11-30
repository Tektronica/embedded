import argparse

from weather_station.acquisition.settings import AcquisitionSettings
from weather_station.acquisition.recording import RecordingService
from weather_station.shared.db.sqlite_writer import SQLiteMeasurementWriter


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage acquisition devices and sensor locations")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list paired devices and registered sensors")
    revoke = commands.add_parser("revoke", help="disable a remote device credential")
    revoke.add_argument("device_id")
    location = commands.add_parser("set-location", help="set a sensor's physical location")
    location.add_argument("sensor_id")
    location.add_argument("location_id")
    arguments = parser.parse_args()

    writer = SQLiteMeasurementWriter(AcquisitionSettings.from_config().database_path)
    if arguments.command == "list":
        devices = writer.list_remote_devices()
        sensors = writer.list_sensors()
        if not devices and not sensors:
            print("No remote devices are paired.")
            return
        sensors_by_device: dict[str, list[tuple[str, str, str]]] = {}
        for sensor_id, sensor_type, device_id, _, location_id in sensors:
            sensors_by_device.setdefault(device_id, []).append(
                (sensor_id, sensor_type, location_id)
            )
        for device_id, enabled, last_seen_at in devices:
            state = "enabled" if enabled else "disabled"
            print(f"{device_id}\t{state}\t{last_seen_at or 'never'}")
            for sensor_id, sensor_type, location_id in sensors_by_device.get(device_id, []):
                print(f"  {sensor_id}\t{sensor_type}\t{location_id}")
        local_sensors = [
            sensor for sensor in sensors if sensor[3] == "local"
        ]
        if local_sensors:
            print("local:rpi-station\tlocal")
            for sensor_id, sensor_type, _, _, location_id in local_sensors:
                print(f"  {sensor_id}\t{sensor_type}\t{location_id}")
        return

    if arguments.command == "revoke":
        if not writer.revoke_remote_device(arguments.device_id):
            parser.error(f"Remote device {arguments.device_id!r} is not enabled or is unknown")
        print(f"Revoked remote device {arguments.device_id!r}")
        return

    if not RecordingService(writer).set_sensor_location(
        arguments.sensor_id, arguments.location_id
    ):
        parser.error(f"Sensor {arguments.sensor_id!r} is unknown")
    print(f"Set location for sensor {arguments.sensor_id!r} to {arguments.location_id!r}")


if __name__ == "__main__":
    main()
