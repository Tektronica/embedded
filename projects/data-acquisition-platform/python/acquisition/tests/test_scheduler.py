import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_acquisition.acquisition.catalog import RELATIVE_HUMIDITY, TEMPERATURE
from data_acquisition.acquisition.errors import InvalidAcquisitionConfiguration
from data_acquisition.acquisition.recording import RecordingService
from data_acquisition.acquisition.scheduler import AcquisitionScheduler
from data_acquisition.acquisition.sources.local.detection import DetectedInstrument
from data_acquisition.acquisition.sources.local.observations import make_observation
from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter
from data_acquisition.shared.records import ObservationRecord


def sample_observations(instrument_id: str) -> list[ObservationRecord]:
    timestamp = datetime.now(timezone.utc)
    return [
        make_observation(
            instrument_id,
            "temperature_humidity",
            TEMPERATURE.key,
            294.65,
            TEMPERATURE.si_unit,
            timestamp,
        ),
        make_observation(
            instrument_id,
            "temperature_humidity",
            RELATIVE_HUMIDITY.key,
            0.44,
            RELATIVE_HUMIDITY.si_unit,
            timestamp,
        ),
    ]


class InstrumentStub:
    instrument_type = "temperature_humidity"

    def __init__(self, instrument_id: str, fails: bool = False) -> None:
        self.instrument_id = instrument_id
        self.fails = fails
        self.closed = False
        self.read_count = 0

    def read(self) -> list[ObservationRecord]:
        self.read_count += 1
        if self.fails:
            raise RuntimeError("instrument unavailable")
        return sample_observations(self.instrument_id)

    def close(self) -> None:
        self.closed = True


class FakeClock:
    def __init__(self) -> None:
        self.current = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current += delta


class RecorderSpy:
    def __init__(self, fails: bool = False) -> None:
        self.cutoffs: list[datetime] = []
        self.fails = fails
        self.registrations: list[tuple[str, str, str | None, str | None]] = []

    def register_instrument(
        self,
        instrument_id: str,
        instrument_type: str,
        location_id: str | None = None,
        display_name: str | None = None,
    ) -> None:
        self.registrations.append((instrument_id, instrument_type, location_id, display_name))

    def record_observations(self, observations: list[ObservationRecord]) -> int:
        return len(observations)

    def prune_observed_before(self, cutoff: datetime) -> int:
        self.cutoffs.append(cutoff)
        if self.fails:
            raise RuntimeError("database locked")
        return 3


class AcquisitionSchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "observations.sqlite3"
        self.recorder = RecordingService(SQLiteRecordWriter(self.path))

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_registers_detected_instruments_and_stores_their_first_observations(self) -> None:
        instrument = InstrumentStub("instrument-am2302")
        AcquisitionScheduler(
            [DetectedInstrument(instrument, instrument.read())],
            self.recorder,
            60,
            30,
        )

        recent = SQLiteRecordReader(self.path).recent_observations(limit=10)

        self.assertEqual({item.instrument_id for item in recent}, {"instrument-am2302"})
        self.assertEqual(len(recent), 2)

    def test_registers_location_from_detected_instrument_configuration(self) -> None:
        instrument = InstrumentStub("ambient-outdoor-01")
        AcquisitionScheduler(
            [
                DetectedInstrument(
                    instrument,
                    instrument.read(),
                    "outdoor",
                    "Outdoor ambient",
                )
            ],
            self.recorder,
            60,
            30,
        )

        registered = SQLiteRecordReader(self.path).instruments()[0]
        self.assertEqual(registered.location_id, "outdoor")
        self.assertEqual(registered.display_name, "Outdoor ambient")

    def test_one_failing_instrument_does_not_stop_the_others(self) -> None:
        good = InstrumentStub("good")
        flaky = InstrumentStub("flaky")
        collector = AcquisitionScheduler(
            [
                DetectedInstrument(good, good.read()),
                DetectedInstrument(flaky, flaky.read()),
            ],
            self.recorder,
            60,
            30,
        )
        flaky.fails = True

        with self.assertLogs(level="ERROR"):
            stored = collector.collect_once()

        self.assertEqual(stored, 2)

    def test_run_closes_every_instrument_on_interrupt(self) -> None:
        instruments = [InstrumentStub("a"), InstrumentStub("b")]
        collector = AcquisitionScheduler(
            [DetectedInstrument(instrument, instrument.read()) for instrument in instruments],
            self.recorder,
            1,
            30,
        )

        with patch("data_acquisition.acquisition.scheduler.time.sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                collector.run()

        self.assertTrue(all(instrument.closed for instrument in instruments))

    def test_rejects_non_positive_poll_interval_or_retention(self) -> None:
        instrument = InstrumentStub("instrument-am2302")
        with self.assertRaisesRegex(InvalidAcquisitionConfiguration, "poll_interval_seconds"):
            AcquisitionScheduler([DetectedInstrument(instrument, [])], self.recorder, 0, 30)
        with self.assertRaisesRegex(InvalidAcquisitionConfiguration, "retention_days"):
            AcquisitionScheduler([DetectedInstrument(instrument, [])], self.recorder, 60, 0)

    def _run_with_sleeps(
        self, scheduler: AcquisitionScheduler, clock: FakeClock, sleeps: list[timedelta]
    ) -> None:
        remaining = iter(sleeps)

        def fake_sleep(_: float) -> None:
            try:
                clock.advance(next(remaining))
            except StopIteration:
                raise KeyboardInterrupt

        with patch("data_acquisition.acquisition.scheduler.time.sleep", side_effect=fake_sleep):
            with self.assertRaises(KeyboardInterrupt):
                scheduler.run()

    def test_prunes_at_startup_then_at_most_once_per_hour(self) -> None:
        instrument = InstrumentStub("instrument-am2302")
        clock, spy = FakeClock(), RecorderSpy()
        scheduler = AcquisitionScheduler(
            [DetectedInstrument(instrument, [])], spy, 60, 7, clock  # type: ignore[arg-type]
        )
        start = clock.current

        with self.assertLogs(level="INFO") as logs:
            self._run_with_sleeps(
                scheduler,
                clock,
                [timedelta(minutes=30), timedelta(minutes=29), timedelta(minutes=2)],
            )

        self.assertEqual(
            spy.cutoffs,
            [start - timedelta(days=7), start + timedelta(minutes=61) - timedelta(days=7)],
        )
        self.assertIn("Pruned 3 observations older than", logs.output[0])

    def test_pruning_failure_is_logged_and_collection_continues(self) -> None:
        instrument = InstrumentStub("instrument-am2302")
        clock, spy = FakeClock(), RecorderSpy(fails=True)
        scheduler = AcquisitionScheduler(
            [DetectedInstrument(instrument, [])], spy, 60, 7, clock  # type: ignore[arg-type]
        )

        with self.assertLogs(level="ERROR"):
            self._run_with_sleeps(scheduler, clock, [timedelta(hours=2)])

        self.assertEqual(instrument.read_count, 1)
        self.assertEqual(len(spy.cutoffs), 2)

    def test_allows_no_local_instruments_when_remote_ingestion_is_available(self) -> None:
        scheduler = AcquisitionScheduler([], self.recorder, 60, 30)

        self.assertEqual(scheduler.collect_once(), 0)


if __name__ == "__main__":
    unittest.main()
