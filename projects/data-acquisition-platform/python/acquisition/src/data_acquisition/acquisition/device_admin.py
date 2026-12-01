import argparse

from data_acquisition.acquisition.settings import AcquisitionSettings
from data_acquisition.acquisition.recording import RecordingService
from data_acquisition.shared.db.sqlite_writer import SQLiteMeasurementWriter


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage acquisition devices and sensor locations")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list paired devices and registered sensors")
    revoke = commands.add_parser("revoke", help="disable a remote device credential")
    revoke.add_argument("device_id")
    location = commands.add_parser("set-location", help="set a sensor's physical location")
    location.add_argument("sensor_id")
    location.add_argument("location_id")
    rename = commands.add_parser("set-name", help="set a sensor's display name")
    rename.add_argument("sensor_id")
    rename.add_argument("display_name")
    arguments = parser.parse_args()

    writer = SQLiteMeasurementWriter(AcquisitionSettings.from_config().database_path)
    if arguments.command == "list":
        devices = writer.list_remote_devices()
        sensors = writer.list_sensors()
        if not devices and not sensors:
            print("No remote devices are paired.")
            return
        sensors_by_device: dict[str, list[tuple[str, str, str, str]]] = {}
        for sensor_id, display_name, sensor_type, device_id, _, location_id in sensors:
            sensors_by_device.setdefault(device_id, []).append(
                (display_name or sensor_id, sensor_id, sensor_type, location_id)
            )
        for device_id, enabled, last_seen_at in devices:
            state = "enabled" if enabled else "disabled"
            print(f"{device_id}\t{state}\t{last_seen_at or 'never'}")
            for name, sensor_id, sensor_type, location_id in sensors_by_device.get(device_id, []):
                print(f"  {name} [{sensor_id}]\t{sensor_type}\t{location_id}")
        local_sensors = [
            sensor for sensor in sensors if sensor[4] == "local"
        ]
        if local_sensors:
            print("local:rpi-station\tlocal")
            for sensor_id, display_name, sensor_type, _, _, location_id in local_sensors:
                print(f"  {display_name or sensor_id} [{sensor_id}]\t{sensor_type}\t{location_id}")
        return

    if arguments.command == "revoke":
        if not writer.revoke_remote_device(arguments.device_id):
            parser.error(f"Remote device {arguments.device_id!r} is not enabled or is unknown")
        print(f"Revoked remote device {arguments.device_id!r}")
        return

    recording = RecordingService(writer)
    if arguments.command == "set-location":
        if not recording.set_sensor_location(arguments.sensor_id, arguments.location_id):
            parser.error(f"Sensor {arguments.sensor_id!r} is unknown")
        print(f"Set location for sensor {arguments.sensor_id!r} to {arguments.location_id!r}")
        return

    if not recording.set_sensor_name(arguments.sensor_id, arguments.display_name):
        parser.error(f"Sensor {arguments.sensor_id!r} is unknown")
    print(f"Set display name for sensor {arguments.sensor_id!r} to {arguments.display_name!r}")


if __name__ == "__main__":
    main()
