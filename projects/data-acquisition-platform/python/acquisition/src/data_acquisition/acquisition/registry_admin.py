import argparse

from data_acquisition.acquisition.settings import AcquisitionSettings
from data_acquisition.acquisition.recording import RecordingService
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage acquisition nodes and instruments")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list nodes and registered instruments")
    disable = commands.add_parser("disable-node", help="disable a remote node credential")
    disable.add_argument("node_id")
    location = commands.add_parser("set-location", help="set an instrument's location")
    location.add_argument("instrument_id")
    location.add_argument("location_id")
    rename = commands.add_parser("set-name", help="set an instrument's display name")
    rename.add_argument("instrument_id")
    rename.add_argument("display_name")
    arguments = parser.parse_args()

    writer = SQLiteRecordWriter(AcquisitionSettings.from_config().database_path)
    if arguments.command == "list":
        nodes = writer.list_remote_nodes()
        instruments = writer.list_instruments()
        if not nodes and not instruments:
            print("No nodes are registered.")
            return
        instruments_by_node: dict[str, list[tuple[str, str, str, str]]] = {}
        for instrument_id, display_name, instrument_type, node_id, _, location_id in instruments:
            instruments_by_node.setdefault(node_id, []).append(
                (display_name or instrument_id, instrument_id, instrument_type, location_id)
            )
        for node_id, enabled, last_contact_at in nodes:
            state = "enabled" if enabled else "disabled"
            print(f"{node_id}\t{state}\t{last_contact_at or 'never'}")
            for name, instrument_id, instrument_type, location_id in instruments_by_node.get(node_id, []):
                print(f"  {name} [{instrument_id}]\t{instrument_type}\t{location_id}")
        local_instruments = [
            instrument for instrument in instruments if instrument[4] == "local"
        ]
        if local_instruments:
            print("local:rpi-station\tlocal")
            for instrument_id, display_name, instrument_type, _, _, location_id in local_instruments:
                print(f"  {display_name or instrument_id} [{instrument_id}]\t{instrument_type}\t{location_id}")
        return

    if arguments.command == "disable-node":
        if not writer.disable_remote_node(arguments.node_id):
            parser.error(f"Remote node {arguments.node_id!r} is not enabled or is unknown")
        print(f"Disabled remote node {arguments.node_id!r}")
        return

    recording = RecordingService(writer)
    if arguments.command == "set-location":
        if not recording.set_instrument_location(arguments.instrument_id, arguments.location_id):
            parser.error(f"Instrument {arguments.instrument_id!r} is unknown")
        print(
            f"Set location for instrument {arguments.instrument_id!r} "
            f"to {arguments.location_id!r}"
        )
        return

    if not recording.set_instrument_name(arguments.instrument_id, arguments.display_name):
        parser.error(f"Instrument {arguments.instrument_id!r} is unknown")
    print(
        f"Set display name for instrument {arguments.instrument_id!r} "
        f"to {arguments.display_name!r}"
    )


if __name__ == "__main__":
    main()
