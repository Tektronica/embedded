import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from data_acquisition.shared.db.sqlite_writer import SQLiteMeasurementWriter
from data_acquisition.shared.db import SCHEMA_VERSION, legacy_schema_sql
from data_acquisition.shared.errors import MeasurementIdentityConflict, SensorRegistrationConflict
from data_acquisition.shared.measurements import Measurement
from data_acquisition.shared.registry import TEMPERATURE


def measurement(
    observed_at: datetime, sensor_id: str = "sensor-am2302"
) -> Measurement:
    return Measurement(
        sensor_id=sensor_id,
        observed_at=observed_at,
        property_id=TEMPERATURE.property_id,
        value=294.65,
        unit=TEMPERATURE.si_unit,
    )


class DeleteObservedBeforeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "readings.sqlite3"
        self.writer = SQLiteMeasurementWriter(self.path)
        self.writer.register_sensor("sensor-am2302", "temperature_humidity")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def stored_observed_at(self) -> list[str]:
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute("SELECT observed_at FROM measurements ORDER BY observed_at")
            return [row[0] for row in rows]

    def test_deletes_only_rows_older_than_the_cutoff_and_returns_the_count(self) -> None:
        cutoff = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
        self.writer.save_many(
            [
                measurement(cutoff - timedelta(days=5)),
                measurement(cutoff - timedelta(microseconds=1)),
                measurement(cutoff),
                measurement(cutoff + timedelta(microseconds=1)),
            ]
        )

        deleted = self.writer.delete_observed_before(cutoff)

        self.assertEqual(deleted, 2)
        self.assertEqual(
            self.stored_observed_at(),
            [cutoff.isoformat(), (cutoff + timedelta(microseconds=1)).isoformat()],
        )

    def test_compares_in_utc_when_the_cutoff_has_another_offset(self) -> None:
        cutoff = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)
        local = timezone(timedelta(hours=-5))
        self.writer.save_many([measurement(cutoff - timedelta(hours=1)), measurement(cutoff + timedelta(hours=1))])

        deleted = self.writer.delete_observed_before(cutoff.astimezone(local))

        self.assertEqual(deleted, 1)

    def test_repeated_measurement_id_is_idempotent_but_cannot_change_contents(self) -> None:
        item = measurement(datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc))
        self.writer.save_many([item])

        self.assertEqual(self.writer.save_many([item]), 0)
        with self.assertRaises(MeasurementIdentityConflict):
            self.writer.save_many([item.model_copy(update={"value": 300.0})])

    def test_successful_local_recording_updates_node_last_seen(self) -> None:
        self.writer.save_many([measurement(datetime.now(timezone.utc))])

        with sqlite3.connect(self.path) as connection:
            row = connection.execute(
                "SELECT last_contact_at FROM nodes WHERE node_id = 'local:rpi-station'"
            ).fetchone()
        self.assertIsNotNone(row[0])

    def test_identity_conflict_rolls_back_earlier_rows_in_the_same_batch(self) -> None:
        timestamp = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)
        existing = measurement(timestamp)
        self.writer.save_many([existing])

        with self.assertRaises(MeasurementIdentityConflict):
            self.writer.save_many(
                [
                    measurement(timestamp + timedelta(seconds=1)),
                    existing.model_copy(update={"value": 300.0}),
                ]
            )

        with sqlite3.connect(self.path) as connection:
            count = connection.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
        self.assertEqual(count, 1)

    def test_remote_device_owns_multiple_server_assigned_sensor_ids(self) -> None:
        registered = self.writer.enroll_remote_device(
            "esp32-buoy",
            [
                ("temperature-humidity", "temperature_humidity"),
                ("wind", "wind"),
            ],
            "a" * 64,
        )

        self.assertEqual([key for key, _ in registered], ["temperature-humidity", "wind"])
        self.assertEqual(len({sensor_id for _, sensor_id in registered}), 2)
        self.assertTrue(self.writer.has_remote_devices())
        self.assertEqual(self.writer.authenticate_remote_device("a" * 64), "esp32-buoy")
        self.assertIsNone(self.writer.list_remote_devices()[0][2])
        sensors = {
            sensor_id: device_id
            for sensor_id, _, _, device_id, _, _ in self.writer.list_sensors()
            if device_id == "esp32-buoy"
        }
        self.assertEqual(set(sensors), {sensor_id for _, sensor_id in registered})
        self.assertEqual(set(sensors.values()), {"esp32-buoy"})

        repaired = self.writer.enroll_remote_device(
            "esp32-buoy",
            [
                ("temperature-humidity", "temperature_humidity"),
                ("wind", "wind"),
            ],
            "b" * 64,
        )
        self.assertEqual(repaired, registered)
        self.assertEqual(self.writer.authenticate_remote_device("b" * 64), "esp32-buoy")
        self.assertIsNone(self.writer.authenticate_remote_device("a" * 64))

        self.assertTrue(self.writer.revoke_remote_device("esp32-buoy"))
        self.assertFalse(self.writer.has_remote_devices())
        self.assertIsNone(self.writer.authenticate_remote_device("b" * 64))
        self.assertFalse(self.writer.revoke_remote_device("esp32-buoy"))

    def test_valid_remote_recording_updates_node_last_seen(self) -> None:
        sensor_id = self.writer.enroll_remote_device(
            "esp32-buoy", [("temperature", "temperature_humidity")], "a" * 64
        )[0][1]

        self.writer.save_many(
            [measurement(datetime.now(timezone.utc), sensor_id=sensor_id)]
        )

        device = next(
            item for item in self.writer.list_remote_devices() if item[0] == "esp32-buoy"
        )
        self.assertIsNotNone(device[2])

    def test_rejects_sensor_key_reuse_with_a_different_type_atomically(self) -> None:
        self.writer.enroll_remote_device(
            "esp32-buoy", [("probe", "probe_temperature")], "a" * 64
        )

        with self.assertRaises(SensorRegistrationConflict):
            self.writer.enroll_remote_device(
                "esp32-buoy",
                [("probe", "wind"), ("new-sensor", "wind")],
                "b" * 64,
            )

        self.assertEqual(
            self.writer.authenticate_remote_device("a" * 64),
            "esp32-buoy",
        )
        self.assertIsNone(self.writer.authenticate_remote_device("b" * 64))

    def test_sensor_location_is_managed_in_the_registry(self) -> None:
        self.assertTrue(self.writer.set_sensor_location("sensor-am2302", "indoor"))
        self.assertFalse(self.writer.set_sensor_location("missing", "indoor"))
        sensor = self.writer.list_sensors()[0]
        self.assertEqual(sensor[0], "sensor-am2302")
        self.assertEqual(sensor[3], "local:rpi-station")
        self.assertEqual(sensor[5], "indoor")

    def test_sensor_name_is_separate_from_stable_identifier(self) -> None:
        self.writer.register_sensor(
            "sensor-am2302", "temperature_humidity", display_name="Outdoor ambient"
        )
        self.assertTrue(self.writer.set_sensor_name("sensor-am2302", "Garden sensor"))
        self.assertFalse(self.writer.set_sensor_name("missing", "Unknown"))

        with sqlite3.connect(self.path) as connection:
            row = connection.execute(
                "SELECT sensor_id, display_name FROM sensors WHERE sensor_id = 'sensor-am2302'"
            ).fetchone()
        self.assertEqual(row, ("sensor-am2302", "Garden sensor"))

    def test_omitted_local_metadata_does_not_overwrite_cli_settings(self) -> None:
        self.writer.set_sensor_location("sensor-am2302", "greenhouse")
        self.writer.set_sensor_name("sensor-am2302", "Greenhouse sensor")

        self.writer.register_sensor("sensor-am2302", "temperature_humidity")

        with sqlite3.connect(self.path) as connection:
            row = connection.execute(
                "SELECT location_id, display_name FROM sensors WHERE sensor_id = 'sensor-am2302'"
            ).fetchone()
        self.assertEqual(row, ("greenhouse", "Greenhouse sensor"))

    def test_existing_version_one_database_is_migrated_without_losing_data(self) -> None:
        legacy_path = Path(self.directory.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(
                """
                CREATE TABLE schema_version (version INTEGER NOT NULL);
                INSERT INTO schema_version (version) VALUES (1);
                CREATE TABLE sensors (sensor_id TEXT PRIMARY KEY, sensor_type TEXT NOT NULL);
                CREATE TABLE measurements (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, observed_at TEXT NOT NULL,
                    sensor_id TEXT NOT NULL REFERENCES sensors(sensor_id), property_id TEXT NOT NULL,
                    value REAL NOT NULL, unit TEXT NOT NULL, quality TEXT NOT NULL, uncertainty REAL
                );
                CREATE INDEX measurements_sensor_property_time
                    ON measurements (sensor_id, property_id, observed_at DESC);
                INSERT INTO sensors VALUES ('sensor-am2302', 'temperature_humidity');
                """
            )
            connection.execute(
                """
                INSERT INTO measurements
                    (id, created_at, observed_at, sensor_id, property_id, value, unit, quality, uncertainty)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
                    "2026-01-10T12:00:00+00:00",
                    "2026-01-10T12:00:00+00:00",
                    "sensor-am2302",
                    TEMPERATURE.property_id,
                    294.65,
                    TEMPERATURE.si_unit,
                    "valid",
                    None,
                ),
            )

        migrated = SQLiteMeasurementWriter(legacy_path)

        with sqlite3.connect(legacy_path) as connection:
            version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
            source = connection.execute(
                "SELECT source FROM sensors WHERE sensor_id = 'sensor-am2302'"
            ).fetchone()[0]
            device_id = connection.execute(
                "SELECT device_id FROM sensors WHERE sensor_id = 'sensor-am2302'"
            ).fetchone()[0]
            count = connection.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertEqual(source, "local")
        self.assertEqual(device_id, "local:rpi-station")
        self.assertEqual(count, 1)
        self.assertFalse(migrated.has_remote_devices())

    def test_existing_version_two_database_moves_remote_credentials_to_devices(self) -> None:
        legacy_path = Path(self.directory.name) / "legacy-v2.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(
                """
                CREATE TABLE schema_version (version INTEGER NOT NULL);
                INSERT INTO schema_version VALUES (2);
                CREATE TABLE sensors (
                    sensor_id TEXT PRIMARY KEY, sensor_type TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'local'
                );
                CREATE TABLE remote_sensor_credentials (
                    sensor_id TEXT PRIMARY KEY REFERENCES sensors(sensor_id),
                    credential_hash TEXT NOT NULL UNIQUE,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_seen_at TEXT
                );
                CREATE TABLE measurements (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, observed_at TEXT NOT NULL,
                    sensor_id TEXT NOT NULL REFERENCES sensors(sensor_id), property_id TEXT NOT NULL,
                    value REAL NOT NULL, unit TEXT NOT NULL, quality TEXT NOT NULL, uncertainty REAL
                );
                CREATE INDEX measurements_sensor_property_time
                    ON measurements (sensor_id, property_id, observed_at DESC);
                INSERT INTO sensors VALUES ('sensor-am2302', 'temperature_humidity', 'local');
                INSERT INTO sensors VALUES ('legacy-remote-sensor', 'temperature_humidity', 'remote');
                INSERT INTO remote_sensor_credentials
                    VALUES ('legacy-remote-sensor', 'cafe-hash', 1, '2026-11-30T12:00:00+00:00');
                """
            )
            connection.execute(
                """
                INSERT INTO measurements
                    (id, created_at, observed_at, sensor_id, property_id, value, unit, quality, uncertainty)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
                    "2026-01-10T12:00:00+00:00",
                    "2026-01-10T12:00:00+00:00",
                    "legacy-remote-sensor",
                    TEMPERATURE.property_id,
                    294.65,
                    TEMPERATURE.si_unit,
                    "valid",
                    None,
                ),
            )

        migrated = SQLiteMeasurementWriter(legacy_path)

        with sqlite3.connect(legacy_path) as connection:
            version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
            device = connection.execute(
                "SELECT node_id, credential_hash, enabled FROM nodes WHERE source = 'remote'"
            ).fetchone()
            sensor = connection.execute(
                "SELECT device_id, device_sensor_key FROM sensors WHERE source = 'remote'"
            ).fetchone()
            measurement_count = connection.execute(
                "SELECT COUNT(*) FROM measurements"
            ).fetchone()[0]
            old_table = connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'remote_sensor_credentials'"
            ).fetchone()
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertEqual(device, ("legacy-remote-sensor", "cafe-hash", 1))
        self.assertEqual(sensor, ("legacy-remote-sensor", "legacy-remote-sensor"))
        self.assertEqual(measurement_count, 1)
        self.assertIsNone(old_table)
        self.assertEqual(
            migrated.authenticate_remote_device("cafe-hash"),
            "legacy-remote-sensor",
        )

    def test_existing_version_three_database_adds_optional_display_name(self) -> None:
        legacy_path = Path(self.directory.name) / "legacy-v3.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(
                """
                CREATE TABLE schema_version (version INTEGER NOT NULL);
                INSERT INTO schema_version VALUES (3);
                CREATE TABLE devices (
                    device_id TEXT PRIMARY KEY, source TEXT NOT NULL, credential_hash TEXT UNIQUE,
                    enabled INTEGER NOT NULL DEFAULT 1, last_seen_at TEXT
                );
                INSERT INTO devices VALUES ('local:rpi-station', 'local', NULL, 1, NULL);
                CREATE TABLE sensors (
                    sensor_id TEXT PRIMARY KEY, sensor_type TEXT NOT NULL, source TEXT NOT NULL,
                    device_id TEXT NOT NULL REFERENCES devices(device_id), device_sensor_key TEXT,
                    location_id TEXT NOT NULL DEFAULT 'unassigned'
                );
                INSERT INTO sensors VALUES (
                    'ambient-01', 'temperature_humidity', 'local',
                    'local:rpi-station', NULL, 'unassigned'
                );
                CREATE TABLE measurements (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, observed_at TEXT NOT NULL,
                    sensor_id TEXT NOT NULL REFERENCES sensors(sensor_id), property_id TEXT NOT NULL,
                    value REAL NOT NULL, unit TEXT NOT NULL, quality TEXT NOT NULL, uncertainty REAL
                );
                """
            )

        SQLiteMeasurementWriter(legacy_path)

        with sqlite3.connect(legacy_path) as connection:
            version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(devices)")
            }
            sensor = connection.execute(
                "SELECT sensor_id, location_id, display_name FROM sensors"
            ).fetchone()
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertIn("display_name", columns)
        self.assertEqual(sensor, ("ambient-01", "unassigned", None))

    def test_existing_version_four_database_migrates_measurements_to_observations(self) -> None:
        legacy_path = Path(self.directory.name) / "legacy-v4.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(legacy_schema_sql())
            connection.execute("INSERT INTO schema_version (version) VALUES (4)")
            connection.execute(
                """
                INSERT INTO sensors
                    (sensor_id, sensor_type, source, device_id, location_id, display_name)
                VALUES ('sensor-am2302', 'temperature_humidity', 'local',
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
                    "sensor-am2302",
                    TEMPERATURE.property_id,
                    294.65,
                    TEMPERATURE.si_unit,
                ),
            )

        SQLiteMeasurementWriter(legacy_path)

        with sqlite3.connect(legacy_path) as connection:
            version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
            row = connection.execute(
                """
                SELECT o.id, o.observed_at, o.received_at, o.value_number,
                       s.stream_key, s.unit, d.display_name, n.node_id
                FROM observations AS o
                JOIN streams AS s USING (stream_id)
                JOIN devices AS d USING (device_id)
                JOIN nodes AS n USING (node_id)
                """
            ).fetchone()
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertEqual(
            row,
            (
                "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
                "2026-01-10T12:00:00+00:00",
                "2026-01-10T12:05:00+00:00",
                294.65,
                TEMPERATURE.property_id,
                TEMPERATURE.si_unit,
                "Ambient",
                "local:rpi-station",
            ),
        )

    def test_existing_version_five_database_adds_node_metadata_without_data_loss(self) -> None:
        legacy_path = Path(self.directory.name) / "legacy-v5.sqlite3"
        connection = sqlite3.connect(legacy_path)
        try:
            connection.executescript(
                """
                CREATE TABLE schema_version (version INTEGER NOT NULL);
                INSERT INTO schema_version VALUES (5);
                CREATE TABLE nodes (
                    node_id TEXT PRIMARY KEY, source TEXT NOT NULL,
                    credential_hash TEXT UNIQUE, enabled INTEGER NOT NULL DEFAULT 1,
                    last_contact_at TEXT
                );
                INSERT INTO nodes VALUES (
                    'node-01', 'remote', NULL, 1, '2026-02-01T12:00:00+00:00'
                );
                """
            )
        finally:
            connection.close()

        SQLiteMeasurementWriter(legacy_path)

        connection = sqlite3.connect(legacy_path)
        try:
            version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
            row = connection.execute(
                """
                SELECT node_id, last_contact_at, display_name, location_id
                FROM nodes WHERE node_id = 'node-01'
                """
            ).fetchone()
        finally:
                connection.close()
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertEqual(
            row,
            ("node-01", "2026-02-01T12:00:00+00:00", None, "unassigned"),
        )


if __name__ == "__main__":
    unittest.main()
