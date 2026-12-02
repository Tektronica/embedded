import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from data_acquisition.shared.db import SCHEMA_VERSION
from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter
from data_acquisition.shared.errors import (
    DatabaseUnavailable,
    RecordPersistenceError,
    SchemaVersionMismatch,
)
from data_acquisition.shared.records import (
    ArtifactRecord,
    EventRecord,
    ObservationRecord,
    StreamDefinition,
)


class SQLiteRecordReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "platform.sqlite3"

    def tearDown(self) -> None:
        self.directory.cleanup()

    def _create_populated_database(self) -> SQLiteRecordWriter:
        writer = SQLiteRecordWriter(self.path)
        writer.register_node("node-01", "remote", "credential-hash")
        writer.register_instrument(
            "instrument-01",
            "node-01",
            "temperature_humidity",
            instrument_key="th-01",
            display_name="Greenhouse ambient",
            location_id="greenhouse",
        )
        writer.register_stream(
            StreamDefinition(
                instrument_id="instrument-01",
                stream_key="air-temperature",
                value_type="number",
                unit="http://qudt.org/vocab/unit/K",
                metadata={"label": "Temperature"},
            )
        )
        return writer

    def test_missing_database_is_reported_and_not_created(self) -> None:
        with self.assertRaises(DatabaseUnavailable):
            SQLiteRecordReader(self.path).nodes()
        self.assertFalse(self.path.exists())

    def test_reads_node_instrument_and_stream_records(self) -> None:
        self._create_populated_database()

        reader = SQLiteRecordReader(self.path)
        node = next(item for item in reader.nodes() if item.node_id == "node-01")
        instrument = reader.instruments()[0]
        stream = reader.streams("instrument-01")[0]

        self.assertEqual((node.node_id, node.source, node.instrument_count), ("node-01", "remote", 1))
        self.assertEqual(instrument.instrument_id, "instrument-01")
        self.assertEqual(instrument.node_id, "node-01")
        self.assertEqual(instrument.instrument_type, "temperature_humidity")
        self.assertEqual(instrument.instrument_key, "th-01")
        self.assertEqual(instrument.location_id, "greenhouse")
        self.assertEqual(stream.stream_key, "air-temperature")
        self.assertEqual(stream.metadata, {"label": "Temperature"})

    def test_reads_observations_in_ascending_order_with_limit(self) -> None:
        writer = self._create_populated_database()
        start = datetime(2026, 10, 1, tzinfo=timezone.utc)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id="instrument-01",
                    stream_key="air-temperature",
                    observed_at=start + timedelta(minutes=minute),
                    value=290.0 + minute,
                )
                for minute in range(5)
            ]
        )

        history = SQLiteRecordReader(self.path).observations(
            "instrument-01", "air-temperature", since=start, limit=3
        )

        self.assertEqual([item.value for item in history], [292.0, 293.0, 294.0])

    def test_aggregates_numeric_observations_in_time_buckets(self) -> None:
        writer = self._create_populated_database()
        start = datetime(2026, 10, 1, tzinfo=timezone.utc)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id="instrument-01",
                    stream_key="air-temperature",
                    observed_at=start + timedelta(minutes=minute),
                    value=value,
                )
                for minute, value in ((1, 10), (2, 20), (11, 40))
            ]
        )

        buckets = SQLiteRecordReader(self.path).aggregate_observations(
            "instrument-01",
            "air-temperature",
            start,
            start + timedelta(minutes=20),
            bucket_seconds=600,
        )

        self.assertEqual(
            [(item.value, item.count) for item in buckets],
            [(15.0, 2), (40.0, 1)],
        )

    def test_latest_observation_before_is_strict_and_returns_one_record(self) -> None:
        writer = self._create_populated_database()
        start = datetime(2026, 10, 1, tzinfo=timezone.utc)
        cutoff = start + timedelta(minutes=3)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id="instrument-01",
                    stream_key="air-temperature",
                    observed_at=start + timedelta(minutes=minute),
                    value=290.0 + minute,
                )
                for minute in (0, 2, 3, 5)
            ]
        )

        latest = SQLiteRecordReader(self.path).latest_observation_before(cutoff)

        self.assertIsNotNone(latest)
        self.assertEqual(latest.value, 292.0)
        self.assertEqual(
            SQLiteRecordReader(self.path).latest_observation_before(start),
            None,
        )

    def test_reads_event_and_artifact_records_with_instrument_identity(self) -> None:
        writer = self._create_populated_database()
        now = datetime.now(timezone.utc)
        event = EventRecord(
            event_type="capture.completed",
            occurred_at=now,
            instrument_id="instrument-01",
            payload={"frames": 2},
        )
        artifact = ArtifactRecord(
            media_type="image/jpeg",
            uri="file:///var/lib/platform/capture.jpg",
            observed_at=now,
            instrument_id="instrument-01",
            stream_key="air-temperature",
        )
        writer.save_event(event)
        writer.save_artifact(artifact)

        reader = SQLiteRecordReader(self.path)

        self.assertEqual(reader.events(), [event.model_copy(update={"node_id": "node-01"})])
        self.assertEqual(
            reader.artifacts("instrument-01"),
            [artifact.model_copy(update={"node_id": "node-01"})],
        )

    def test_rejects_an_unsupported_schema_version(self) -> None:
        SQLiteRecordWriter(self.path)
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "UPDATE schema_version SET version = ?", (SCHEMA_VERSION + 1,)
            )

        with self.assertRaises(SchemaVersionMismatch):
            SQLiteRecordReader(self.path).nodes()

    def test_connection_is_read_only(self) -> None:
        self._create_populated_database()
        reader = SQLiteRecordReader(self.path)

        with self.assertRaises(RecordPersistenceError):
            with reader._connection() as connection:
                connection.execute(
                    "INSERT INTO nodes (node_id, source) VALUES ('x', 'local')"
                )


if __name__ == "__main__":
    unittest.main()
