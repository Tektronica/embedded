import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from weather_station.shared.contracts import RegisteredSensor
from weather_station.shared.db import SCHEMA_VERSION, schema_sql
from weather_station.shared.db.sqlite_reader import SQLiteMeasurementReader
from weather_station.shared.errors import (
    DatabaseUnavailable,
    MeasurementPersistenceError,
    SchemaVersionMismatch,
)
from weather_station.shared.registry import TEMPERATURE


class SQLiteMeasurementReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "weather.sqlite3"

    def tearDown(self) -> None:
        self.directory.cleanup()

    def _create(self, version: int = SCHEMA_VERSION) -> None:
        with sqlite3.connect(self.path) as connection:
            connection.executescript(schema_sql())
            connection.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))

    def test_missing_database_is_reported_and_not_created(self) -> None:
        with self.assertRaises(DatabaseUnavailable):
            SQLiteMeasurementReader(self.path).latest()
        self.assertFalse(self.path.exists())

    def test_reads_registered_sensors(self) -> None:
        self._create()
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "INSERT INTO sensors (sensor_id, sensor_type) VALUES ('sensor-am2302', 'temperature_humidity')"
            )

        sensors = SQLiteMeasurementReader(self.path).registered_sensors()

        self.assertEqual(
            sensors,
            [
                RegisteredSensor(
                    sensor_id="sensor-am2302",
                    sensor_type="temperature_humidity",
                    source="local",
                    device_id="local:rpi-station",
                    location_id="unassigned",
                    device_enabled=True,
                    device_last_seen_at=None,
                )
            ],
        )

    def test_reads_device_and_location_health_fields(self) -> None:
        self._create()
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                """
                INSERT INTO devices (device_id, source, credential_hash, enabled, last_seen_at)
                VALUES ('node-01', 'remote', 'hash', 0, '2026-10-20T07:00:00+00:00')
                """
            )
            connection.execute(
                """
                INSERT INTO sensors
                    (sensor_id, sensor_type, source, device_id, device_sensor_key, location_id)
                VALUES ('sensor-remote', 'temperature_humidity', 'remote', 'node-01', 'th-01', 'greenhouse')
                """
            )

        sensor = SQLiteMeasurementReader(self.path).registered_sensors()[0]

        self.assertEqual(sensor.sensor_id, "sensor-remote")
        self.assertEqual(sensor.source, "remote")
        self.assertEqual(sensor.device_id, "node-01")
        self.assertEqual(sensor.location_id, "greenhouse")
        self.assertFalse(sensor.device_enabled)
        self.assertEqual(sensor.device_last_seen_at, datetime(2026, 10, 20, 7, 0, tzinfo=timezone.utc))

    def test_rejects_an_unsupported_schema_version(self) -> None:
        self._create(version=SCHEMA_VERSION + 1)

        with self.assertRaises(SchemaVersionMismatch):
            SQLiteMeasurementReader(self.path).latest()

    def test_series_keeps_the_newest_rows_in_ascending_order(self) -> None:
        self._create()
        start = datetime(2026, 10, 1, tzinfo=timezone.utc)
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "INSERT INTO sensors (sensor_id, sensor_type) VALUES ('sensor-am2302', 'temperature_humidity')"
            )
            for minute in range(5):
                observed_at = (start + timedelta(minutes=minute)).isoformat()
                connection.execute(
                    "INSERT INTO measurements VALUES (?, ?, ?, 'sensor-am2302', ?, ?, ?, 'valid', NULL)",
                    (str(uuid4()), observed_at, observed_at, TEMPERATURE.property_id, 290.0 + minute, TEMPERATURE.si_unit),
                )

        history = SQLiteMeasurementReader(self.path).series(
            "sensor-am2302", TEMPERATURE.property_id, start, limit=3
        )

        self.assertEqual([item.measurement.value for item in history], [292.0, 293.0, 294.0])

    def test_latest_before_returns_the_newest_row_per_property_strictly_before_the_cutoff(self) -> None:
        self._create()
        start = datetime(2026, 10, 1, tzinfo=timezone.utc)
        cutoff = start + timedelta(minutes=3)
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "INSERT INTO sensors (sensor_id, sensor_type) VALUES ('sensor-bme280', 'temperature_humidity')"
            )
            connection.execute(
                "INSERT INTO sensors (sensor_id, sensor_type) VALUES ('sensor-am2302', 'temperature_humidity')"
            )
            self._insert_temperature(connection, "sensor-am2302", start, 290.0)
            self._insert_temperature(connection, "sensor-am2302", start + timedelta(minutes=2), 292.0)
            self._insert_temperature(connection, "sensor-am2302", cutoff, 293.0)
            self._insert_temperature(connection, "sensor-am2302", start + timedelta(minutes=5), 295.0)
            self._insert_temperature(connection, "sensor-bme280", start + timedelta(minutes=1), 280.0)

        latest = SQLiteMeasurementReader(self.path).latest_before(cutoff)

        self.assertEqual(
            [(item.measurement.sensor_id, item.measurement.value) for item in latest],
            [("sensor-am2302", 292.0), ("sensor-bme280", 280.0)],
        )

    def test_latest_before_is_empty_when_no_row_qualifies(self) -> None:
        self._create()
        start = datetime(2026, 10, 1, tzinfo=timezone.utc)
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "INSERT INTO sensors (sensor_id, sensor_type) VALUES ('sensor-am2302', 'temperature_humidity')"
            )
            self._insert_temperature(connection, "sensor-am2302", start, 290.0)

        self.assertEqual(SQLiteMeasurementReader(self.path).latest_before(start), [])

    @staticmethod
    def _insert_temperature(
        connection: sqlite3.Connection, sensor_id: str, observed_at: datetime, value: float
    ) -> None:
        connection.execute(
            "INSERT INTO measurements VALUES (?, ?, ?, ?, ?, ?, ?, 'valid', NULL)",
            (
                str(uuid4()),
                observed_at.isoformat(),
                observed_at.isoformat(),
                sensor_id,
                TEMPERATURE.property_id,
                value,
                TEMPERATURE.si_unit,
            ),
        )

    def test_connection_is_read_only(self) -> None:
        self._create()
        reader = SQLiteMeasurementReader(self.path)

        with self.assertRaises(MeasurementPersistenceError):
            with reader._connection() as connection:
                connection.execute("INSERT INTO sensors (sensor_id, sensor_type) VALUES ('x', 'uv')")


if __name__ == "__main__":
    unittest.main()
