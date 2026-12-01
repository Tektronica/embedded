import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from data_acquisition.shared.db import SCHEMA_VERSION, legacy_schema_sql
from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter
from data_acquisition.shared.errors import (
    InstrumentRegistrationConflict,
    RecordIdentityConflict,
)
from data_acquisition.shared.records import (
    ObservationRecord,
    StreamDefinition,
    StreamSpecification,
)

STREAM_KEY = "air-temperature"
STREAM_UNIT = "http://qudt.org/vocab/unit/K"


def observation(
    observed_at: datetime,
    instrument_id: str = "instrument-01",
    value: float = 294.65,
) -> ObservationRecord:
    return ObservationRecord(
        instrument_id=instrument_id,
        stream_key=STREAM_KEY,
        observed_at=observed_at,
        value=value,
    )


class SQLiteRecordWriterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "platform.sqlite3"
        self.writer = SQLiteRecordWriter(self.path)
        self.writer.register_node("node-01", "local")
        self.writer.register_instrument(
            "instrument-01", "node-01", "temperature_humidity"
        )
        self.writer.register_stream(
            StreamDefinition(
                instrument_id="instrument-01",
                stream_key=STREAM_KEY,
                value_type="number",
                unit=STREAM_UNIT,
            )
        )

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_deletes_only_observations_older_than_cutoff_and_returns_count(self) -> None:
        cutoff = datetime(2026, 1, 10, 12, tzinfo=timezone.utc)
        self.writer.save_observations(
            [
                observation(cutoff - timedelta(days=5)),
                observation(cutoff - timedelta(microseconds=1)),
                observation(cutoff),
                observation(cutoff + timedelta(microseconds=1)),
            ]
        )

        deleted = self.writer.delete_observed_before(cutoff)

        self.assertEqual(deleted, 2)
        self.assertEqual(
            [
                item.observed_at
                for item in SQLiteRecordReader(self.path).observations(
                    "instrument-01", STREAM_KEY
                )
            ],
            [cutoff, cutoff + timedelta(microseconds=1)],
        )

    def test_compares_cutoff_in_utc(self) -> None:
        cutoff = datetime(2026, 1, 10, 12, tzinfo=timezone.utc)
        local = timezone(timedelta(hours=-5))
        self.writer.save_observations(
            [observation(cutoff - timedelta(hours=1)), observation(cutoff + timedelta(hours=1))]
        )

        self.assertEqual(self.writer.delete_observed_before(cutoff.astimezone(local)), 1)

    def test_observation_identity_is_idempotent_but_cannot_change_contents(self) -> None:
        item = observation(datetime(2026, 1, 10, 12, tzinfo=timezone.utc))
        self.assertEqual(self.writer.save_observations([item]), 1)

        self.assertEqual(self.writer.save_observations([item]), 0)
        with self.assertRaises(RecordIdentityConflict):
            self.writer.save_observations([item.model_copy(update={"value": 300.0})])

    def test_identity_conflict_rolls_back_earlier_rows_in_the_same_batch(self) -> None:
        timestamp = datetime(2026, 1, 10, 12, tzinfo=timezone.utc)
        existing = observation(timestamp)
        self.writer.save_observations([existing])

        with self.assertRaises(RecordIdentityConflict):
            self.writer.save_observations(
                [
                    observation(timestamp + timedelta(seconds=1)),
                    existing.model_copy(update={"value": 300.0}),
                ]
            )

        with sqlite3.connect(self.path) as connection:
            count = connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        self.assertEqual(count, 1)

    def test_local_recording_updates_node_contact_time(self) -> None:
        self.writer.save_observations([observation(datetime.now(timezone.utc))])

        node = next(
            item
            for item in SQLiteRecordReader(self.path).nodes()
            if item.node_id == "node-01"
        )
        self.assertIsNotNone(node.last_contact_at)

    def test_remote_node_enrollment_assigns_ids_and_rotates_credentials(self) -> None:
        streams = [
            StreamSpecification(
                stream_key=STREAM_KEY,
                value_type="number",
                unit=STREAM_UNIT,
            )
        ]
        instruments = [
            ("temperature", "temperature_humidity", streams),
            ("wind", "wind", streams),
        ]

        registered = self.writer.enroll_remote_node("esp32-node", instruments, "a" * 64)

        self.assertEqual([key for key, _ in registered], ["temperature", "wind"])
        self.assertEqual(len({instrument_id for _, instrument_id in registered}), 2)
        self.assertTrue(self.writer.has_enabled_remote_nodes())
        self.assertEqual(self.writer.authenticate_node("a" * 64), "esp32-node")
        self.assertEqual(
            {item.instrument_id for item in SQLiteRecordReader(self.path).instruments()},
            {"instrument-01", *(instrument_id for _, instrument_id in registered)},
        )

        repaired = self.writer.enroll_remote_node("esp32-node", instruments, "b" * 64)

        self.assertEqual(repaired, registered)
        self.assertEqual(self.writer.authenticate_node("b" * 64), "esp32-node")
        self.assertIsNone(self.writer.authenticate_node("a" * 64))
        self.assertTrue(self.writer.disable_remote_node("esp32-node"))
        self.assertFalse(self.writer.has_enabled_remote_nodes())
        self.assertIsNone(self.writer.authenticate_node("b" * 64))

    def test_rejects_reuse_of_instrument_key_with_a_different_type_atomically(self) -> None:
        stream = StreamSpecification(stream_key=STREAM_KEY, value_type="number", unit=STREAM_UNIT)
        self.writer.enroll_remote_node(
            "esp32-node",
            [("probe", "probe_temperature", [stream])],
            "a" * 64,
        )

        with self.assertRaises(InstrumentRegistrationConflict):
            self.writer.enroll_remote_node(
                "esp32-node",
                [
                    ("probe", "wind", [stream]),
                    ("new-instrument", "wind", [stream]),
                ],
                "b" * 64,
            )

        self.assertEqual(self.writer.authenticate_node("a" * 64), "esp32-node")
        self.assertIsNone(self.writer.authenticate_node("b" * 64))

    def test_instrument_display_metadata_is_independent_of_stable_id(self) -> None:
        self.assertTrue(self.writer.set_instrument_location("instrument-01", "greenhouse"))
        self.assertTrue(self.writer.set_instrument_name("instrument-01", "Outdoor ambient"))
        self.assertFalse(self.writer.set_instrument_name("missing", "Unknown"))

        instrument = SQLiteRecordReader(self.path).instruments()[0]
        self.assertEqual(instrument.instrument_id, "instrument-01")
        self.assertEqual(instrument.location_id, "greenhouse")
        self.assertEqual(instrument.display_name, "Outdoor ambient")

    def test_v4_database_migrates_measurements_to_observations_and_normalizes_stream_key(self) -> None:
        legacy_path = Path(self.directory.name) / "legacy-v4.sqlite3"
        legacy_key = "urn:weather-station:property:air-temperature"
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(legacy_schema_sql())
            connection.execute("INSERT INTO schema_version (version) VALUES (4)")
            connection.execute(
                """
                INSERT INTO sensors
                    (sensor_id, sensor_type, source, device_id, location_id, display_name)
                VALUES ('instrument-01', 'temperature_humidity', 'local',
                        'local:rpi-station', 'greenhouse', 'Ambient')
                """
            )
            connection.execute(
                """
                INSERT INTO measurements
                    (id, created_at, observed_at, sensor_id, property_id, value, unit, quality, uncertainty)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'valid', NULL)
                """,
                (
                    "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
                    "2026-01-10T12:05:00+00:00",
                    "2026-01-10T12:00:00+00:00",
                    "instrument-01",
                    legacy_key,
                    294.65,
                    STREAM_UNIT,
                ),
            )

        SQLiteRecordWriter(legacy_path)

        reader = SQLiteRecordReader(legacy_path)
        stream = reader.streams("instrument-01")[0]
        record = reader.observations("instrument-01", STREAM_KEY)[0]
        with sqlite3.connect(legacy_path) as connection:
            version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
            old_tables = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name IN ('sensors', 'measurements', 'devices')"
            ).fetchall()
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertEqual(stream.stream_key, STREAM_KEY)
        self.assertEqual(record.value, 294.65)
        self.assertEqual(record.observed_at, datetime(2026, 1, 10, 12, tzinfo=timezone.utc))
        self.assertEqual(old_tables, [])

    def test_v6_schema_migration_renames_device_columns_and_remaps_stream_references(self) -> None:
        legacy_path = Path(self.directory.name) / "legacy-v6.sqlite3"
        old_stream_id = "old-stream-id"
        legacy_key = "urn:weather-station:property:air-temperature"
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(
                """
                CREATE TABLE schema_version (version INTEGER NOT NULL);
                INSERT INTO schema_version VALUES (6);
                CREATE TABLE nodes (
                    node_id TEXT PRIMARY KEY, source TEXT NOT NULL, credential_hash TEXT UNIQUE,
                    enabled INTEGER NOT NULL DEFAULT 1, last_contact_at TEXT,
                    display_name TEXT, location_id TEXT NOT NULL DEFAULT 'unassigned'
                );
                CREATE TABLE devices (
                    device_id TEXT PRIMARY KEY, node_id TEXT NOT NULL REFERENCES nodes(node_id),
                    device_type TEXT NOT NULL, device_key TEXT, display_name TEXT,
                    location_id TEXT NOT NULL DEFAULT 'unassigned', UNIQUE(node_id, device_key)
                );
                CREATE TABLE streams (
                    stream_id TEXT PRIMARY KEY, device_id TEXT NOT NULL REFERENCES devices(device_id),
                    stream_key TEXT NOT NULL, value_type TEXT NOT NULL, unit TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}', UNIQUE(device_id, stream_key)
                );
                CREATE TABLE observations (
                    id TEXT PRIMARY KEY, stream_id TEXT NOT NULL REFERENCES streams(stream_id),
                    observed_at TEXT NOT NULL, received_at TEXT NOT NULL, value_json TEXT NOT NULL,
                    value_number REAL, quality TEXT NOT NULL, uncertainty REAL
                );
                INSERT INTO nodes (node_id, source) VALUES ('node-01', 'remote');
                INSERT INTO devices (device_id, node_id, device_type)
                    VALUES ('instrument-01', 'node-01', 'temperature_humidity');
                INSERT INTO streams
                    (stream_id, device_id, stream_key, value_type, unit)
                    VALUES ('old-stream-id', 'instrument-01', 'urn:weather-station:property:air-temperature',
                            'number', 'http://qudt.org/vocab/unit/K');
                INSERT INTO observations
                    (id, stream_id, observed_at, received_at, value_json, value_number, quality)
                    VALUES ('064c253e-fca2-4c5c-90d8-6f7a43d451b1', 'old-stream-id',
                            '2026-01-10T12:00:00+00:00', '2026-01-10T12:05:00+00:00',
                            '294.65', 294.65, 'valid');
                """
            )

        SQLiteRecordWriter(legacy_path)

        reader = SQLiteRecordReader(legacy_path)
        record = reader.observations("instrument-01", STREAM_KEY)[0]
        with sqlite3.connect(legacy_path) as connection:
            version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
            stream_id = connection.execute(
                "SELECT stream_id FROM streams WHERE instrument_id = ? AND stream_key = ?",
                ("instrument-01", STREAM_KEY),
            ).fetchone()[0]
            old_stream = connection.execute(
                "SELECT 1 FROM streams WHERE stream_id = ?", (old_stream_id,)
            ).fetchone()
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertEqual(record.value, 294.65)
        self.assertNotEqual(stream_id, old_stream_id)
        self.assertIsNone(old_stream)

    def test_v7_migration_preserves_observations_and_artifact_stream_links(self) -> None:
        legacy_path = Path(self.directory.name) / "legacy-v7.sqlite3"
        old_stream_id = "old-stream-id"
        legacy_key = "urn:weather-station:property:air-temperature"
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(
                """
                CREATE TABLE schema_version (version INTEGER NOT NULL);
                INSERT INTO schema_version VALUES (7);
                CREATE TABLE nodes (
                    node_id TEXT PRIMARY KEY, source TEXT NOT NULL, credential_hash TEXT UNIQUE,
                    enabled INTEGER NOT NULL DEFAULT 1, last_contact_at TEXT,
                    display_name TEXT, location_id TEXT NOT NULL DEFAULT 'unassigned'
                );
                CREATE TABLE instruments (
                    instrument_id TEXT PRIMARY KEY, node_id TEXT NOT NULL REFERENCES nodes(node_id),
                    instrument_type TEXT NOT NULL, instrument_key TEXT, display_name TEXT,
                    location_id TEXT NOT NULL DEFAULT 'unassigned'
                );
                CREATE TABLE streams (
                    stream_id TEXT PRIMARY KEY, instrument_id TEXT NOT NULL REFERENCES instruments(instrument_id),
                    stream_key TEXT NOT NULL, value_type TEXT NOT NULL, unit TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}', UNIQUE(instrument_id, stream_key)
                );
                CREATE TABLE observations (
                    id TEXT PRIMARY KEY, stream_id TEXT NOT NULL REFERENCES streams(stream_id),
                    observed_at TEXT NOT NULL, received_at TEXT NOT NULL, value_json TEXT NOT NULL,
                    value_number REAL, quality TEXT NOT NULL, uncertainty REAL
                );
                CREATE TABLE events (
                    event_id TEXT PRIMARY KEY, node_id TEXT REFERENCES nodes(node_id),
                    instrument_id TEXT REFERENCES instruments(instrument_id), event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL, received_at TEXT NOT NULL,
                    schema_version INTEGER NOT NULL, payload_json TEXT NOT NULL
                );
                CREATE TABLE artifacts (
                    artifact_id TEXT PRIMARY KEY, node_id TEXT REFERENCES nodes(node_id),
                    instrument_id TEXT REFERENCES instruments(instrument_id),
                    stream_id TEXT REFERENCES streams(stream_id), media_type TEXT NOT NULL,
                    uri TEXT NOT NULL, checksum_sha256 TEXT, size_bytes INTEGER,
                    observed_at TEXT NOT NULL, received_at TEXT NOT NULL, metadata_json TEXT NOT NULL
                );
                INSERT INTO nodes (node_id, source) VALUES ('node-01', 'remote');
                INSERT INTO instruments (instrument_id, node_id, instrument_type)
                    VALUES ('instrument-01', 'node-01', 'temperature_humidity');
                INSERT INTO streams
                    (stream_id, instrument_id, stream_key, value_type, unit)
                    VALUES ('old-stream-id', 'instrument-01', 'urn:weather-station:property:air-temperature',
                            'number', 'http://qudt.org/vocab/unit/K');
                INSERT INTO observations
                    (id, stream_id, observed_at, received_at, value_json, value_number, quality)
                    VALUES ('064c253e-fca2-4c5c-90d8-6f7a43d451b1', 'old-stream-id',
                            '2026-01-10T12:00:00+00:00', '2026-01-10T12:05:00+00:00',
                            '294.65', 294.65, 'valid');
                INSERT INTO artifacts
                    (artifact_id, instrument_id, stream_id, media_type, uri, observed_at, received_at, metadata_json)
                    VALUES ('064c253e-fca2-4c5c-90d8-6f7a43d451b2', 'instrument-01', 'old-stream-id',
                            'image/jpeg', 'file:///capture.jpg', '2026-01-10T12:00:00+00:00',
                            '2026-01-10T12:05:00+00:00', '{}');
                """
            )

        SQLiteRecordWriter(legacy_path)

        reader = SQLiteRecordReader(legacy_path)
        self.assertEqual(
            reader.observations("instrument-01", STREAM_KEY)[0].value,
            294.65,
        )
        self.assertEqual(reader.artifacts("instrument-01")[0].stream_key, STREAM_KEY)


if __name__ == "__main__":
    unittest.main()
