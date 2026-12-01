import smtplib
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from data_acquisition.notifications import boot
from data_acquisition.notifications.boot import (
    format_offline_gap,
    last_observation_before,
    read_uptime,
    run_boot,
)
from data_acquisition.notifications.contracts import Notification
from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter
from data_acquisition.shared.records import ObservationRecord, StreamDefinition

ZONE = timezone(timedelta(hours=-5), "EST")
NOW = datetime(2026, 10, 21, 14, 5, tzinfo=ZONE)
UPTIME = timedelta(minutes=5)
STARTED_AT = NOW - UPTIME


def temperature(
    observed_at: datetime, instrument_id: str = "sensor-am2302"
) -> ObservationRecord:
    return ObservationRecord(
        instrument_id=instrument_id,
        stream_key="air-temperature",
        observed_at=observed_at,
        value=293.15,
    )


class ReaderFake:
    def __init__(self, observations: list[ObservationRecord]) -> None:
        self._observations = observations

    def latest_observation_before(self, cutoff: datetime) -> ObservationRecord | None:
        earlier = [item for item in self._observations if item.observed_at < cutoff]
        return max(earlier, key=lambda item: item.observed_at) if earlier else None


class NotifierFake:
    def __init__(self, failure: Exception | None = None) -> None:
        self.sent: list[Notification] = []
        self._failure = failure

    def create(self) -> "NotifierFake":
        return self

    def send(self, notification: Notification) -> None:
        if self._failure:
            raise self._failure
        self.sent.append(notification)


class ReadUptimeTests(unittest.TestCase):
    def test_reads_the_first_field_of_the_uptime_file(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "uptime"
            path.write_text("12345.67 54321.00\n")

            self.assertEqual(read_uptime(path), timedelta(seconds=12345.67))


class FormatOfflineGapTests(unittest.TestCase):
    def test_formats_minutes_hours_and_days(self) -> None:
        cases = {
            timedelta(seconds=20): "less than 1 min",
            timedelta(minutes=12): "12 min",
            timedelta(hours=3, minutes=12): "3 h 12 min",
            timedelta(days=1, hours=4): "1 day 4 h",
            timedelta(days=2, hours=1, minutes=40): "2 days 1 h",
        }
        for gap, expected in cases.items():
            with self.subTest(gap=gap):
                self.assertEqual(format_offline_gap(gap), expected)


class LastObservationBeforeTests(unittest.TestCase):
    def test_ignores_later_observations_and_picks_the_newest_earlier_one(self) -> None:
        newest = temperature(STARTED_AT - timedelta(minutes=10), "sensor-bme280")
        reader = ReaderFake(
            [
                temperature(STARTED_AT - timedelta(hours=2)),
                newest,
                temperature(STARTED_AT + timedelta(minutes=1)),
            ]
        )

        self.assertEqual(last_observation_before(reader, STARTED_AT), newest)

    def test_no_observations_returns_none(self) -> None:
        self.assertIsNone(last_observation_before(ReaderFake([]), STARTED_AT))

    def test_missing_database_returns_none(self) -> None:
        with TemporaryDirectory() as directory:
            reader = SQLiteRecordReader(Path(directory) / "missing.sqlite3")

            self.assertIsNone(last_observation_before(reader, STARTED_AT))

    def test_database_query_ignores_observations_after_start(self) -> None:
        earlier = STARTED_AT - timedelta(hours=1)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "platform.sqlite3"
            writer = SQLiteRecordWriter(path)
            writer.register_node("node-01", "local")
            writer.register_instrument("sensor-am2302", "node-01", "temperature_humidity")
            writer.register_stream(
                StreamDefinition(
                    instrument_id="sensor-am2302",
                    stream_key="air-temperature",
                    value_type="number",
                    unit="http://qudt.org/vocab/unit/K",
                )
            )
            writer.save_observations(
                [
                    temperature(earlier),
                    temperature(STARTED_AT + timedelta(minutes=1)),
                ]
            )

            last = last_observation_before(SQLiteRecordReader(path), STARTED_AT)

        self.assertIsNotNone(last)
        self.assertEqual(last.observed_at, earlier)


class RunBootTests(unittest.TestCase):
    def test_sends_one_email_with_start_and_offline_gap(self) -> None:
        notifier = NotifierFake()
        reader = ReaderFake(
            [temperature(STARTED_AT - timedelta(hours=3, minutes=12))]
        )

        succeeded = run_boot(reader, notifier.create, NOW, lambda: UPTIME)

        self.assertTrue(succeeded)
        self.assertEqual(len(notifier.sent), 1)
        self.assertEqual(notifier.sent[0].subject, "Data acquisition platform started")
        self.assertEqual(
            notifier.sent[0].body,
            "The data acquisition platform started at 2026-10-21 14:00 EST.\n"
            "Last observation before the start: 2026-10-21 10:48 EST "
            "(sensor-am2302/air-temperature).\n"
            "Offline for about 3 h 12 min.\n",
        )

    def test_no_earlier_observation_says_so(self) -> None:
        notifier = NotifierFake()

        run_boot(ReaderFake([]), notifier.create, NOW, lambda: UPTIME)

        self.assertEqual(
            notifier.sent[0].body,
            "The data acquisition platform started at 2026-10-21 14:00 EST.\n"
            "No earlier observation was found.\n",
        )

    def test_send_failure_returns_false(self) -> None:
        notifier = NotifierFake(smtplib.SMTPAuthenticationError(535, b"bad credentials"))

        with self.assertLogs(level="ERROR"):
            succeeded = run_boot(ReaderFake([]), notifier.create, NOW, lambda: UPTIME)

        self.assertFalse(succeeded)


class MainTests(unittest.TestCase):
    def test_send_failure_exits_non_zero(self) -> None:
        with (
            mock.patch.object(boot.NotificationSettings, "from_config"),
            mock.patch.object(boot, "SQLiteRecordReader"),
            mock.patch.object(boot, "run_boot", return_value=False),
            self.assertRaises(SystemExit) as raised,
        ):
            boot.main()

        self.assertEqual(raised.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
