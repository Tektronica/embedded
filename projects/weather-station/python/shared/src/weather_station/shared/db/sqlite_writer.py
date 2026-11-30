import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from weather_station.shared.db import SCHEMA_VERSION, schema_sql
from weather_station.shared.errors import (
    MeasurementIdentityConflict,
    MeasurementPersistenceError,
    SchemaVersionMismatch,
    SensorRegistrationConflict,
)
from weather_station.shared.measurements import Measurement


class SQLiteMeasurementWriter:
    """The only writer of the measurement database. Creates the schema and records its version.

    Stores what it's given. RecordingService validates sensor ids and readings before they get here.
    """

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._apply_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            connection = self._connect()
            yield connection
            connection.commit()
        except sqlite3.Error as error:
            if connection is not None:
                connection.rollback()
            raise MeasurementPersistenceError("SQLite measurement operation failed") from error
        except (MeasurementIdentityConflict, SensorRegistrationConflict):
            if connection is not None:
                connection.rollback()
            raise
        finally:
            if connection is not None:
                connection.close()

    def _apply_schema(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(schema_sql())
            row = connection.execute("SELECT version FROM schema_version").fetchone()
            if row is None:
                self._ensure_sensor_source_column(connection)
                connection.execute(
                    "INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,)
                )
            elif int(row["version"]) == 1:
                self._migrate_v1(connection)
            elif int(row["version"]) != SCHEMA_VERSION:
                raise SchemaVersionMismatch(
                    f"Database schema version {row['version']} does not match {SCHEMA_VERSION}"
                )

    @staticmethod
    def _migrate_v1(connection: sqlite3.Connection) -> None:
        SQLiteMeasurementWriter._ensure_sensor_source_column(connection)
        connection.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))

    @staticmethod
    def _ensure_sensor_source_column(connection: sqlite3.Connection) -> None:
        sensor_columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(sensors)")
        }
        if "source" not in sensor_columns:
            connection.execute(
                "ALTER TABLE sensors ADD COLUMN source TEXT NOT NULL DEFAULT 'local'"
            )

    def register_sensor(self, sensor_id: str, sensor_type: str) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT sensor_type, source FROM sensors WHERE sensor_id = ?",
                (sensor_id,),
            ).fetchone()
            if existing and (
                existing["sensor_type"] != sensor_type or existing["source"] != "local"
            ):
                raise SensorRegistrationConflict(
                    f"Sensor {sensor_id!r} is already registered as a different sensor"
                )
            connection.execute(
                "INSERT OR IGNORE INTO sensors (sensor_id, sensor_type, source) VALUES (?, ?, 'local')",
                (sensor_id, sensor_type),
            )

    def enroll_remote_sensor(
        self, sensor_id: str, sensor_type: str, credential_hash: str
    ) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT sensor_type, source FROM sensors WHERE sensor_id = ?",
                (sensor_id,),
            ).fetchone()
            if existing and (
                existing["sensor_type"] != sensor_type or existing["source"] != "remote"
            ):
                raise SensorRegistrationConflict(
                    f"Sensor {sensor_id!r} is already registered as a different sensor"
                )
            credential_owner = connection.execute(
                "SELECT sensor_id FROM remote_sensor_credentials WHERE credential_hash = ?",
                (credential_hash,),
            ).fetchone()
            if credential_owner and credential_owner["sensor_id"] != sensor_id:
                raise SensorRegistrationConflict("Remote credential is already assigned")
            if existing is None:
                connection.execute(
                    "INSERT INTO sensors (sensor_id, sensor_type, source) VALUES (?, ?, 'remote')",
                    (sensor_id, sensor_type),
                )
            connection.execute(
                """
                INSERT INTO remote_sensor_credentials
                    (sensor_id, credential_hash, enabled, last_seen_at)
                VALUES (?, ?, 1, NULL)
                ON CONFLICT(sensor_id) DO UPDATE SET
                    credential_hash = excluded.credential_hash,
                    enabled = 1,
                    last_seen_at = NULL
                """,
                (sensor_id, credential_hash),
            )

    def authenticate_remote_sensor(self, credential_hash: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT sensor_id
                FROM remote_sensor_credentials
                WHERE credential_hash = ? AND enabled = 1
                """,
                (credential_hash,),
            ).fetchone()
            if row is None:
                return None
            sensor_id = str(row["sensor_id"])
            connection.execute(
                "UPDATE remote_sensor_credentials SET last_seen_at = ? WHERE sensor_id = ?",
                (datetime.now(timezone.utc).isoformat(), sensor_id),
            )
        return sensor_id

    def has_remote_sensors(self) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM remote_sensor_credentials WHERE enabled = 1 LIMIT 1"
            ).fetchone()
        return row is not None

    def list_remote_sensors(self) -> list[tuple[str, str, bool, str | None]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT s.sensor_id, s.sensor_type, c.enabled, c.last_seen_at
                FROM sensors AS s
                JOIN remote_sensor_credentials AS c USING (sensor_id)
                ORDER BY s.sensor_id
                """
            ).fetchall()
        return [
            (
                str(row["sensor_id"]),
                str(row["sensor_type"]),
                bool(row["enabled"]),
                str(row["last_seen_at"]) if row["last_seen_at"] is not None else None,
            )
            for row in rows
        ]

    def revoke_remote_sensor(self, sensor_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE remote_sensor_credentials SET enabled = 0 WHERE sensor_id = ? AND enabled = 1",
                (sensor_id,),
            )
            return cursor.rowcount > 0

    def sensor_type(self, sensor_id: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT sensor_type FROM sensors WHERE sensor_id = ?",
                (sensor_id,),
            ).fetchone()
        return str(row["sensor_type"]) if row else None

    def save(self, measurement: Measurement) -> UUID:
        self.save_many([measurement])
        return measurement.id

    def save_many(self, measurements: list[Measurement]) -> int:
        rows = [
            (
                str(item.id),
                item.created_at.astimezone(timezone.utc).isoformat(),
                item.observed_at.astimezone(timezone.utc).isoformat(),
                item.sensor_id,
                item.property_id,
                item.value,
                item.unit,
                item.quality.value,
                item.uncertainty,
            )
            for item in measurements
        ]
        inserted = 0
        with self._connection() as connection:
            for row in rows:
                cursor = connection.execute(
                    """
                    INSERT INTO measurements
                        (id, created_at, observed_at, sensor_id, property_id, value, unit, quality, uncertainty)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO NOTHING
                    """,
                    row,
                )
                if cursor.rowcount:
                    inserted += 1
                    continue
                existing = connection.execute(
                    """
                    SELECT observed_at, sensor_id, property_id, value, unit, quality, uncertainty
                    FROM measurements WHERE id = ?
                    """,
                    (row[0],),
                ).fetchone()
                if existing is None or tuple(existing) != tuple(row[2:]):
                    raise MeasurementIdentityConflict(
                        f"Measurement id {row[0]!r} already exists with different contents"
                    )
        return inserted

    def delete_observed_before(self, cutoff: datetime) -> int:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM measurements WHERE observed_at < ?",
                (cutoff.astimezone(timezone.utc).isoformat(),),
            )
            return cursor.rowcount
