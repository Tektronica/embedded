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
from data_acquisition.shared.contracts import RegisteredSensor
from data_acquisition.shared.measurements import Measurement, StoredMeasurement
from data_acquisition.shared.registry import TEMPERATURE
from data_acquisition.shared.units import CELSIUS, FAHRENHEIT

ZONE = timezone(timedelta(hours=-5), "EST")
NOW = datetime(2026, 10, 21, 14, 5, tzinfo=ZONE)
RULE = AlarmRule("sensor-am2302", "air-temperature", above=35.0, below=0.0, hysteresis=1.0)
STALE_AFTER = timedelta(minutes=5)


def temperature(celsius: float, observed_at: datetime, sensor_id: str = "sensor-am2302") -> StoredMeasurement:
    return StoredMeasurement(
        "temperature_humidity",
        Measurement(
            sensor_id=sensor_id,
            observed_at=observed_at,
            property_id=TEMPERATURE.property_id,
            value=celsius + 273.15,
            unit=TEMPERATURE.si_unit,
        ),
    )


class ReaderFake:
    def __init__(
        self,
        latest: list[StoredMeasurement],
        registered_sensors: list[RegisteredSensor] | None = None,
    ) -> None:
        self._latest = latest
        self._registered_sensors = registered_sensors or []
        self.reads = 0

    def registered_sensors(self) -> list[RegisteredSensor]:
        return self._registered_sensors

    def sensor_type(self, sensor_id: str) -> str | None:
        return None

    def latest(self) -> list[StoredMeasurement]:
        self.reads += 1
        return self._latest

    def latest_for_sensor(self, sensor_id: str) -> list[StoredMeasurement]:
        return []

    def series(self, sensor_id: str, property_id: str, since: datetime, limit: int = 3000) -> list[StoredMeasurement]:
        return []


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
            database_path=Path(self.directory.name) / "weather.sqlite3",
            state_path=self.store._path,
            stale_after=STALE_AFTER,
            rules=[RULE],
            unit_system=CELSIUS,
        )

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_no_events_never_creates_the_notifier_and_saves_state(self) -> None:
        notifier = NotifierFake()

        succeeded = run_alarms(self.settings, ReaderFake([temperature(20.0, NOW)]), self.store, notifier.create, NOW)

        self.assertTrue(succeeded)
        self.assertEqual(notifier.created, 0)
        self.assertEqual(self.store.load(), AlarmState.empty())

    def test_events_send_one_email_and_save_state(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake([temperature(36.2, NOW - timedelta(minutes=2))])

        succeeded = run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertTrue(succeeded)
        self.assertEqual(len(notifier.sent), 1)
        self.assertEqual(
            notifier.sent[0].body, "sensor-am2302 temperature above 35.0 °C: now 36.2 °C (2026-10-21 14:03 EST)\n"
        )
        self.assertEqual(self.store.load().thresholds, {RULE.key: frozenset({"above"})})

    def test_fahrenheit_default_prints_fahrenheit_and_still_compares_in_celsius(self) -> None:
        self.settings = AlarmSettings(
            self.settings.database_path, self.settings.state_path, STALE_AFTER, [RULE], FAHRENHEIT
        )
        notifier = NotifierFake()

        run_alarms(self.settings, ReaderFake([temperature(30.0, NOW)]), self.store, notifier.create, NOW)
        run_alarms(self.settings, ReaderFake([temperature(36.2, NOW)]), self.store, notifier.create, NOW)

        self.assertEqual(
            [item.body for item in notifier.sent],
            ["sensor-am2302 temperature above 95.0 °F: now 97.2 °F (2026-10-21 14:05 EST)\n"],
        )

    def test_second_run_with_the_same_reading_sends_nothing(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake([temperature(36.2, NOW)])

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)
        run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertEqual(len(notifier.sent), 1)

    def test_many_transitions_share_one_email(self) -> None:
        notifier = NotifierFake()
        other = AlarmRule("sensor-bme280", "air-temperature", above=30.0, below=None, hysteresis=0.0)
        self.settings = AlarmSettings(
            self.settings.database_path, self.settings.state_path, STALE_AFTER, [RULE, other], CELSIUS
        )
        reader = ReaderFake([temperature(36.0, NOW), temperature(31.0, NOW, "sensor-bme280")])

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertEqual(len(notifier.sent), 1)
        self.assertEqual(notifier.sent[0].subject, "Data acquisition platform alarm: 2 events")

    def test_send_failure_keeps_state_and_returns_false(self) -> None:
        notifier = NotifierFake(smtplib.SMTPAuthenticationError(535, b"bad credentials"))
        previous = AlarmState({RULE.key: frozenset({"below"})}, frozenset())
        self.store.save(previous)

        with self.assertLogs(level="ERROR"):
            succeeded = run_alarms(
                self.settings, ReaderFake([temperature(36.2, NOW)]), self.store, notifier.create, NOW
            )

        self.assertFalse(succeeded)
        self.assertEqual(self.store.load(), previous)

    def test_no_rules_skips_the_database(self) -> None:
        self.settings = AlarmSettings(self.settings.database_path, self.settings.state_path, STALE_AFTER, [], CELSIUS)
        reader = ReaderFake([])

        self.assertTrue(run_alarms(self.settings, reader, self.store, NotifierFake().create, NOW))
        self.assertEqual(reader.reads, 0)

    def test_sensor_missing_from_the_database_is_reported_stale(self) -> None:
        notifier = NotifierFake()

        run_alarms(self.settings, ReaderFake([]), self.store, notifier.create, NOW)

        self.assertEqual(notifier.sent[0].body, "sensor-am2302 stale: no readings yet\n")

    def test_unruled_registered_sensor_is_monitored_for_stale_status(self) -> None:
        self.settings = AlarmSettings(
            self.settings.database_path, self.settings.state_path, STALE_AFTER, [], CELSIUS
        )
        notifier = NotifierFake()
        sensor = RegisteredSensor(
            "sensor-remote",
            "temperature_humidity",
            "remote",
            "node-01",
            "greenhouse",
            True,
            None,
        )

        run_alarms(self.settings, ReaderFake([], [sensor]), self.store, notifier.create, NOW)

        self.assertEqual(
            notifier.sent[0].body,
            "Temperature and humidity at greenhouse [sensor-remote] stale: no readings yet\n",
        )

    def test_unruled_registered_sensor_sends_a_recovery_transition(self) -> None:
        self.settings = AlarmSettings(
            self.settings.database_path, self.settings.state_path, STALE_AFTER, [], CELSIUS
        )
        notifier = NotifierFake()
        sensor = RegisteredSensor(
            "sensor-remote",
            "temperature_humidity",
            "remote",
            "node-01",
            "greenhouse",
            True,
            None,
        )
        reader = ReaderFake([], [sensor])

        run_alarms(self.settings, reader, self.store, notifier.create, NOW)
        reader._latest = [temperature(20, NOW, "sensor-remote")]
        run_alarms(self.settings, reader, self.store, notifier.create, NOW)

        self.assertEqual(len(notifier.sent), 2)
        self.assertIn("stale: no readings yet", notifier.sent[0].body)
        self.assertIn("reporting again", notifier.sent[1].body)

    def test_disabled_registered_sensor_is_not_monitored_or_alerted(self) -> None:
        notifier = NotifierFake()
        sensor = RegisteredSensor(
            "sensor-am2302",
            "temperature_humidity",
            "remote",
            "node-01",
            "greenhouse",
            False,
            None,
        )

        run_alarms(self.settings, ReaderFake([], [sensor]), self.store, notifier.create, NOW)

        self.assertEqual(notifier.sent, [])
        self.assertEqual(self.store.load().stale, frozenset())


if __name__ == "__main__":
    unittest.main()
