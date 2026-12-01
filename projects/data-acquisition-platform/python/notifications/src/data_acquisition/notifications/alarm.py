import logging
import sys
from collections.abc import Callable
from datetime import datetime

from data_acquisition.notifications.alarm_rules import AlarmRule
from data_acquisition.notifications.alarm_state import AlarmStateStore
from data_acquisition.notifications.alarms import (
    AlarmReading,
    InstrumentSnapshot,
    evaluate_alarms,
    format_notification,
)
from data_acquisition.notifications.contracts import Notifier
from data_acquisition.notifications.email import EmailNotifier
from data_acquisition.notifications.settings import AlarmSettings, load_smtp_settings
from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.errors import PlatformError
from data_acquisition.shared.records import InstrumentInfo, ObservationRecord, StreamDefinition
from data_acquisition.shared.units import CELSIUS, UnitSystem


def read_snapshots(
    reader: RecordReader,
    instrument_ids: set[str],
    units: UnitSystem,
) -> dict[str, InstrumentSnapshot]:
    snapshots: dict[str, InstrumentSnapshot] = {}
    for instrument_id in instrument_ids:
        streams = reader.streams(instrument_id)
        readings: dict[str, AlarmReading] = {}
        for stream in streams:
            observations = reader.observations(instrument_id, stream.stream_key, limit=1)
            if not observations:
                continue
            observation = observations[-1]
            if not _is_number(observation):
                continue
            value = float(observation.value)
            readings[stream.stream_key] = AlarmReading(
                stream=stream,
                value=units.value(stream, value),
                observed_at=observation.observed_at,
            )
        if readings:
            snapshots[instrument_id] = InstrumentSnapshot(
                last_observed_at=max(reading.observed_at for reading in readings.values()),
                readings=readings,
            )
    return snapshots


def run_alarms(
    settings: AlarmSettings,
    reader: RecordReader,
    store: AlarmStateStore,
    notifier_factory: Callable[[], Notifier],
    now: datetime,
) -> bool:
    """Returns False when the alarm email could not be sent. The state is then left as it was."""
    previous = store.load()
    registered_instruments = reader.instruments()
    registered_ids = {instrument.instrument_id for instrument in registered_instruments}
    monitored_instruments = {
        instrument.instrument_id
        for instrument in registered_instruments
        if instrument.enabled
    }
    monitored_instruments.update(
        rule.instrument_id
        for rule in settings.rules
        if rule.instrument_id not in registered_ids
    )
    snapshots = (
        read_snapshots(reader, monitored_instruments, CELSIUS)
        if monitored_instruments
        else {}
    )
    state, events = evaluate_alarms(
        settings.rules,
        snapshots,
        previous,
        now,
        settings.stale_after,
        monitored_instruments=tuple(monitored_instruments),
    )
    instrument_labels = {
        instrument.instrument_id: instrument.display_name or instrument.instrument_id
        for instrument in registered_instruments
    }
    logging.info(
        "Checked %d instruments and %d rules, %d events",
        len(monitored_instruments),
        len(settings.rules),
        len(events),
    )
    if events:
        try:
            notifier_factory().send(
                format_notification(events, now, settings.unit_system, instrument_labels)
            )
        except (PlatformError, OSError):
            logging.exception("Could not send the alarm email for %d events", len(events))
            return False
        logging.info("Sent alarm email for %d events", len(events))
    store.save(state)
    return True


def _is_number(observation: ObservationRecord) -> bool:
    return isinstance(observation.value, (int, float)) and not isinstance(
        observation.value, bool
    )


def main() -> None:
    """Checks every alarm rule once and exits. A systemd timer runs it every minute."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = AlarmSettings.from_config()
    succeeded = run_alarms(
        settings,
        SQLiteRecordReader(settings.database_path),
        AlarmStateStore(settings.state_path),
        lambda: EmailNotifier(load_smtp_settings()),
        datetime.now().astimezone(),
    )
    sys.exit(0 if succeeded else 1)


if __name__ == "__main__":
    main()
