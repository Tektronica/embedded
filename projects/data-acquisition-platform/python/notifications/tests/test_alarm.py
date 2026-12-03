import smtplib
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from data_acquisition.notifications.alarm import run_alarms
from data_acquisition.notifications.alarm_rules import AlarmRule
from data_acquisition.notifications.alarm_state import AlarmState, AlarmStateStore
from data_acquisition.notifications.contracts import Notification
from data_acquisition.notifications.settings import AlarmSettings
from data_acquisition.shared.records import (
    InstrumentInfo,
    ObservationRecord,
    StreamDefinition,
)
from data_acquisition.shared.units import CELSIUS, FAHRENHEIT, TEMPERATURE_QUANTITY_KIND

ZONE = timezone(timedelta(hours=-5), "EST")
NOW = datetime(2026, 10, 21, 14, 5, tzinfo=ZONE)
STALE_AFTER = timedelta(minutes=5)
TEMPERATURE_STREAM = StreamDefinition(
    instrument_id="sensor-am2302",
    stream_key="air-temperature",
    value_type="number",
    unit="http://qudt.org/vocab/unit/K",
    metadata={
        "label": "Temperature",
        "quantity_kind_uri": TEMPERATURE_QUANTITY_KIND,
        "display_unit": "°C",
        "display_scale": 1.0,
        "display_offset": -273.15,
    },
)
RULE = AlarmRule("sensor-am2302", "air-temperature", above=35.0, below=0.0, hysteresis=1.0)


def temperature(
    celsius: float,
    observed_at: datetime,
    instrument_id: str = "sensor-am2302",
) -> ObservationRecord:
    return ObservationRecord(
        instrument_id=instrument_id,
        stream_key="air-temperature",
        observed_at=observed_at,
        value=celsius + 273.15,
    )


def instrument(
    instrument_id: str,
    *,
    enabled: bool = True,
    display_name: str | None = None,
    location_id: str = "unassigned",
) -> InstrumentInfo:
    return InstrumentInfo(
        instrument_id=instrument_id,
        node_id="node-01",
        source="remote",
        instrument_type="temperature_humidity",
        instrument_key=None,
        display_name=display_name,
        location_id=location_id,
        enabled=enabled,
        last_contact_at=None,
        last_observed_at=None,
        stream_count=1,
    )


class ReaderFake:
    def __init__(
        self,
        observations: list[ObservationRecord],
        instruments: list[InstrumentInfo] | None = None,
    ) -> None:
        self._observations = observations
        self._instruments = instruments or []
        self.read_count = 0

    def instruments(self) -> list[InstrumentInfo]:
        self.read_count += 1
        return self._instruments

    def streams(self, instrument_id: str | None = None) -> list[StreamDefinition]:
        if instrument_id is None:
            return [TEMPERATURE_STREAM]
        return [TEMPERATURE_STREAM.model_copy(update={"instrument_id": instrument_id})]

    def observations(
        self,
        instrument_id: str,
        stream_key: str,
        since: datetime | None = None,
        limit: int = 3000,
    ) -> list[ObservationRecord]:
        matching = [
            item
            for item in self._observations
            if item.instrument_id == instrument_id
            and item.stream_key == stream_key
            and (since is None or item.observed_at >= since)
        ]
        return sorted(matching, key=lambda item: item.observed_at)[:limit]


class NotifierFake:
    def __init__(self, failure: Exception | None = None) -> None:
        self.sent: list[Notification] = []
        self.created = 0
        self._failure = failure

    def create(self) -> "NotifierFake":
        self.created += 1
        return self

    def send(self, notification: Notification) -> None:
        if self._failure:
            raise self._failure
        self.sent.append(notification)


class RunAlarmsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.store = AlarmStateStore(Path(self.directory.name) / "alarm-state.json")
        self.settings = AlarmSettings(
            database_path=Path(self.directory.name) / "platform.sqlite3",
            state_path=self.store._path,
            stale_after=STALE_AFTER,
            rules=[RULE],
            unit_system=CELSIUS,
        )

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_no_events_never_creates_the_notifier_and_saves_state(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake([temperature(20.0, NOW)], [instrument("sensor-am2302")])

        succeeded = run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertTrue(succeeded)
        self.assertEqual(notifier.created, 0)
        self.assertEqual(self.store.load(), AlarmState.empty())

    def test_events_send_one_email_and_save_state(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake(
            [temperature(36.2, NOW - timedelta(minutes=2))],
            [instrument("sensor-am2302")],
        )

        succeeded = run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertTrue(succeeded)
        self.assertEqual(len(notifier.sent), 1)
        self.assertEqual(
            notifier.sent[0].body,
            "sensor-am2302 temperature above 35.0 °C (95.0 °F): "
            "now 36.2 °C (97.2 °F) "
            "(2026-10-21 14:03 EST)\n",
        )
        self.assertEqual(self.store.load().thresholds, {RULE.key: frozenset({"above"})})

    def test_fahrenheit_display_preserves_celsius_alarm_threshold(self) -> None:
        self.settings = AlarmSettings(
            self.settings.database_path,
            self.settings.state_path,
            STALE_AFTER,
            [RULE],
            FAHRENHEIT,
        )
        notifier = NotifierFake()
        reader = ReaderFake([temperature(30.0, NOW)], [instrument("sensor-am2302")])

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)
        reader._observations = [temperature(36.2, NOW)]
        run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertEqual(
            [item.body for item in notifier.sent],
            [
                "sensor-am2302 temperature above 95.0 °F (35.0 °C): "
                "now 97.2 °F (36.2 °C) "
                "(2026-10-21 14:05 EST)\n"
            ],
        )

    def test_second_run_with_the_same_reading_sends_nothing(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake([temperature(36.2, NOW)], [instrument("sensor-am2302")])

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)
        run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertEqual(len(notifier.sent), 1)

    def test_stale_transition_notifies_once_and_recovery_is_silent(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake([], [instrument("sensor-am2302")])

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)
        run_alarms(self.settings, reader, self.store, notifier.create, NOW)
        reader._observations = [temperature(20.0, NOW)]
        run_alarms(self.settings, reader, self.store, notifier.create, NOW)
        reader._observations = []
        run_alarms(
            self.settings,
            reader,
            self.store,
            notifier.create,
            NOW + timedelta(minutes=6),
        )

        self.assertEqual(len(notifier.sent), 2)
        self.assertIn("stale", notifier.sent[0].body)
        self.assertIn("stale", notifier.sent[1].body)

    def test_many_transitions_share_one_email(self) -> None:
        notifier = NotifierFake()
        other_rule = AlarmRule("sensor-bme280", "air-temperature", 30.0, None, 0.0)
        self.settings = AlarmSettings(
            self.settings.database_path,
            self.settings.state_path,
            STALE_AFTER,
            [RULE, other_rule],
            CELSIUS,
        )
        reader = ReaderFake(
            [temperature(36.0, NOW), temperature(31.0, NOW, "sensor-bme280")],
            [instrument("sensor-am2302"), instrument("sensor-bme280")],
        )

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertEqual(len(notifier.sent), 1)
        self.assertEqual(notifier.sent[0].subject, "Data acquisition platform alarm: 2 events")

    def test_send_failure_keeps_state_and_returns_false(self) -> None:
        notifier = NotifierFake(smtplib.SMTPAuthenticationError(535, b"bad credentials"))
        previous = AlarmState({RULE.key: frozenset({"below"})}, frozenset())
        self.store.save(previous)
        reader = ReaderFake([temperature(36.2, NOW)], [instrument("sensor-am2302")])

        with self.assertLogs(level="ERROR"):
            succeeded = run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertFalse(succeeded)
        self.assertEqual(self.store.load(), previous)

    def test_no_rules_only_monitors_registered_instruments_for_staleness(self) -> None:
        self.settings = AlarmSettings(
            self.settings.database_path,
            self.settings.state_path,
            STALE_AFTER,
            [],
            CELSIUS,
        )
        notifier = NotifierFake()
        reader = ReaderFake([], [instrument("remote-instrument", display_name="Greenhouse ambient", location_id="greenhouse")])

        self.assertTrue(run_alarms(self.settings, reader, self.store, notifier.create, NOW))
        self.assertEqual(
            notifier.sent[0].body,
            "Greenhouse ambient stale: no observations yet\n",
        )

    def test_rule_for_unregistered_instrument_is_still_monitored_for_staleness(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake([])

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertEqual(
            notifier.sent[0].body,
            "sensor-am2302 stale: no observations yet\n",
        )

    def test_disabled_registered_instrument_is_not_monitored_or_alerted(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake([], [instrument("sensor-am2302", enabled=False)])

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertEqual(notifier.sent, [])
        self.assertEqual(self.store.load().stale, frozenset())


if __name__ == "__main__":
    unittest.main()
