import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from data_acquisition.shared.db import SCHEMA_VERSION, schema_sql
from data_acquisition.shared.errors import (
    DeviceRegistrationConflict,
    MeasurementIdentityConflict,
    MeasurementPersistenceError,
    SchemaVersionMismatch,
    SensorRegistrationConflict,
)
from data_acquisition.shared.measurements import Measurement

LOCAL_DEVICE_ID = "local:rpi-station"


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
        except (
            DeviceRegistrationConflict,
            MeasurementIdentityConflict,
            SensorRegistrationConflict,
        ):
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
                self._migrate_to_v3(connection)
                version = 3
                connection.execute("INSERT INTO schema_version (version) VALUES (3)")
            else:
                version = int(row["version"])
            if version in (1, 2):
                if version == 1:
                    self._ensure_sensor_source_column(connection)
                self._migrate_to_v3(connection)
                version = 3
                connection.execute("UPDATE schema_version SET version = 3")
            if version == 3:
                self._migrate_to_v4(connection)
                connection.execute(
                    "UPDATE schema_version SET version = ?", (SCHEMA_VERSION,)
                )
            elif version != SCHEMA_VERSION:
                raise SchemaVersionMismatch(
                    f"Database schema version {version} does not match {SCHEMA_VERSION}"
                )

    @staticmethod
    def _migrate_to_v4(connection: sqlite3.Connection) -> None:
        sensor_columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(sensors)")
        }
        if "display_name" not in sensor_columns:
            connection.execute("ALTER TABLE sensors ADD COLUMN display_name TEXT")

    @classmethod
    def _migrate_to_v3(cls, connection: sqlite3.Connection) -> None:
        cls._ensure_sensor_source_column(connection)
        sensor_columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(sensors)")
        }
        if "device_id" not in sensor_columns:
            connection.execute(
                "ALTER TABLE sensors ADD COLUMN device_id TEXT REFERENCES devices(device_id)"
            )
        if "device_sensor_key" not in sensor_columns:
            connection.execute("ALTER TABLE sensors ADD COLUMN device_sensor_key TEXT")
        if "location_id" not in sensor_columns:
            connection.execute(
                "ALTER TABLE sensors ADD COLUMN location_id TEXT NOT NULL DEFAULT 'unassigned'"
            )
        connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS sensors_device_key
            ON sensors (device_id, device_sensor_key)
            """
        )

        if connection.execute(
            "SELECT 1 FROM sensors WHERE source = 'local' LIMIT 1"
        ).fetchone():
            cls._register_local_device(connection)
            connection.execute(
                "UPDATE sensors SET device_id = ? WHERE source = 'local' AND device_id IS NULL",
                (LOCAL_DEVICE_ID,),
            )

        tables = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "remote_sensor_credentials" in tables:
            credentials = connection.execute(
                """
                SELECT sensor_id, credential_hash, enabled, last_seen_at
                FROM remote_sensor_credentials
                """
            ).fetchall()
            for row in credentials:
                device_id = str(row["sensor_id"])
                existing_device = connection.execute(
                    "SELECT source FROM devices WHERE device_id = ?", (device_id,)
                ).fetchone()
                if existing_device and existing_device["source"] != "remote":
                    raise DeviceRegistrationConflict(
                        f"Legacy remote sensor id {device_id!r} conflicts with a local device"
                    )
                connection.execute(
                    """
                    INSERT INTO devices
                        (device_id, source, credential_hash, enabled, last_seen_at)
                    VALUES (?, 'remote', ?, ?, ?)
                    ON CONFLICT(device_id) DO UPDATE SET
                        credential_hash = excluded.credential_hash,
                        enabled = excluded.enabled,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        device_id,
                        str(row["credential_hash"]),
                        int(row["enabled"]),
                        row["last_seen_at"],
                    ),
                )
                connection.execute(
                    """
                    UPDATE sensors
                    SET device_id = ?, device_sensor_key = sensor_id
                    WHERE sensor_id = ? AND source = 'remote'
                    """,
                    (device_id, device_id),
                )
            connection.execute("DROP TABLE remote_sensor_credentials")

        remote_sensors = connection.execute(
            "SELECT sensor_id FROM sensors WHERE source = 'remote' AND device_id IS NULL"
        ).fetchall()
        for row in remote_sensors:
            device_id = str(row["sensor_id"])
            connection.execute(
                """
                INSERT OR IGNORE INTO devices (device_id, source, enabled)
                VALUES (?, 'remote', 0)
                """,
                (device_id,),
            )
            connection.execute(
                """
                UPDATE sensors
                SET device_id = ?, device_sensor_key = sensor_id
                WHERE sensor_id = ?
                """,
                (device_id, device_id),
            )

    @staticmethod
    def _ensure_sensor_source_column(connection: sqlite3.Connection) -> None:
        sensor_columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(sensors)")
        }
        if "source" not in sensor_columns:
            connection.execute(
                "ALTER TABLE sensors ADD COLUMN source TEXT NOT NULL DEFAULT 'local'"
            )

    @staticmethod
    def _register_local_device(connection: sqlite3.Connection) -> None:
        existing = connection.execute(
            "SELECT source FROM devices WHERE device_id = ?", (LOCAL_DEVICE_ID,)
        ).fetchone()
        if existing and existing["source"] != "local":
            raise DeviceRegistrationConflict(
                f"Device id {LOCAL_DEVICE_ID!r} is reserved for the Raspberry Pi"
            )
        connection.execute(
            "INSERT OR IGNORE INTO devices (device_id, source) VALUES (?, 'local')",
            (LOCAL_DEVICE_ID,),
        )

    def register_sensor(
        self,
        sensor_id: str,
        sensor_type: str,
        location_id: str | None = None,
        display_name: str | None = None,
    ) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._register_local_device(connection)
            existing = connection.execute(
                "SELECT sensor_type, source, device_id FROM sensors WHERE sensor_id = ?",
                (sensor_id,),
            ).fetchone()
            if existing and (
                existing["sensor_type"] != sensor_type
                or existing["source"] != "local"
                or existing["device_id"] != LOCAL_DEVICE_ID
            ):
                raise SensorRegistrationConflict(
                    f"Sensor {sensor_id!r} is already registered as a different sensor"
                )
            connection.execute(
                """
                INSERT OR IGNORE INTO sensors
                    (sensor_id, sensor_type, source, device_id, location_id, display_name)
                VALUES (?, ?, 'local', ?, ?, ?)
                """,
                (
                    sensor_id,
                    sensor_type,
                    LOCAL_DEVICE_ID,
                    location_id if location_id is not None else "unassigned",
                    display_name,
                ),
            )
            if location_id is not None:
                connection.execute(
                    "UPDATE sensors SET location_id = ? WHERE sensor_id = ?",
                    (location_id, sensor_id),
                )
            if display_name is not None:
                connection.execute(
                    "UPDATE sensors SET display_name = ? WHERE sensor_id = ?",
                    (display_name, sensor_id),
                )

    def enroll_remote_device(
        self,
        device_id: str,
        sensors: list[tuple[str, str]],
        credential_hash: str,
    ) -> list[tuple[str, str]]:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing_device = connection.execute(
                "SELECT source FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            if existing_device and existing_device["source"] != "remote":
                raise DeviceRegistrationConflict(
                    f"Device {device_id!r} is already registered as a local device"
                )
            credential_owner = connection.execute(
                "SELECT device_id FROM devices WHERE credential_hash = ?",
                (credential_hash,),
            ).fetchone()
            if credential_owner and credential_owner["device_id"] != device_id:
                raise DeviceRegistrationConflict("Remote credential is already assigned")

            if existing_device is None:
                connection.execute(
                    """
                    INSERT INTO devices
                        (device_id, source, credential_hash, enabled, last_seen_at)
                    VALUES (?, 'remote', ?, 1, NULL)
                    """,
                    (device_id, credential_hash),
                )
            else:
                connection.execute(
                    """
                    UPDATE devices
                    SET credential_hash = ?, enabled = 1, last_seen_at = NULL
                    WHERE device_id = ?
                    """,
                    (credential_hash, device_id),
                )

            registered_sensors: list[tuple[str, str]] = []
            for sensor_key, sensor_type in sensors:
                existing_sensor = connection.execute(
                    """
                    SELECT sensor_id, sensor_type
                    FROM sensors
                    WHERE device_id = ? AND device_sensor_key = ?
                    """,
                    (device_id, sensor_key),
                ).fetchone()
                if existing_sensor:
                    if existing_sensor["sensor_type"] != sensor_type:
                        raise SensorRegistrationConflict(
                            f"Sensor key {sensor_key!r} is already registered with a different type"
                        )
                    sensor_id = str(existing_sensor["sensor_id"])
                else:
                    sensor_id = str(uuid4())
                    connection.execute(
                        """
                        INSERT INTO sensors
                            (sensor_id, sensor_type, source, device_id, device_sensor_key, display_name)
                        VALUES (?, ?, 'remote', ?, ?, ?)
                        """,
                        (sensor_id, sensor_type, device_id, sensor_key, sensor_key),
                    )
                registered_sensors.append((sensor_key, sensor_id))

            return registered_sensors

    def authenticate_remote_device(self, credential_hash: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT device_id
                FROM devices
                WHERE credential_hash = ? AND source = 'remote' AND enabled = 1
                """,
                (credential_hash,),
            ).fetchone()
            if row is None:
                return None
            return str(row["device_id"])

    def has_remote_devices(self) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM devices
                WHERE source = 'remote' AND enabled = 1 LIMIT 1
                """
            ).fetchone()
        return row is not None

    def list_remote_devices(self) -> list[tuple[str, bool, str | None]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT device_id, enabled, last_seen_at
                FROM devices
                WHERE source = 'remote'
                ORDER BY device_id
                """
            ).fetchall()
        return [
            (
                str(row["device_id"]),
                bool(row["enabled"]),
                str(row["last_seen_at"]) if row["last_seen_at"] is not None else None,
            )
            for row in rows
        ]

    def list_sensors(self) -> list[tuple[str, str | None, str, str, str, str]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT sensor_id, display_name, sensor_type, device_id, source, location_id
                FROM sensors
                ORDER BY sensor_id
                """
            ).fetchall()
        return [
            (
                str(row["sensor_id"]),
                str(row["display_name"]) if row["display_name"] is not None else None,
                str(row["sensor_type"]),
                str(row["device_id"]),
                str(row["source"]),
                str(row["location_id"]),
            )
            for row in rows
        ]

    def revoke_remote_device(self, device_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE devices SET enabled = 0
                WHERE device_id = ? AND source = 'remote' AND enabled = 1
                """,
                (device_id,),
            )
            return cursor.rowcount > 0

    def set_sensor_location(self, sensor_id: str, location_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE sensors SET location_id = ? WHERE sensor_id = ?",
                (location_id, sensor_id),
            )
            return cursor.rowcount > 0

    def set_sensor_name(self, sensor_id: str, display_name: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE sensors SET display_name = ? WHERE sensor_id = ?",
                (display_name, sensor_id),
            )
            return cursor.rowcount > 0

    def sensor_type(self, sensor_id: str, device_id: str | None = None) -> str | None:
        with self._connection() as connection:
            if device_id is None:
                row = connection.execute(
                    "SELECT sensor_type FROM sensors WHERE sensor_id = ?",
                    (sensor_id,),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT sensor_type FROM sensors
                    WHERE sensor_id = ? AND device_id = ?
                    """,
                    (sensor_id, device_id),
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
            if rows:
                received_at = datetime.now(timezone.utc).isoformat()
                for sensor_id in {row[3] for row in rows}:
                    connection.execute(
                        """
                        UPDATE devices
                        SET last_seen_at = ?
                        WHERE device_id = (
                            SELECT device_id FROM sensors WHERE sensor_id = ?
                        )
                        """,
                        (received_at, sensor_id),
                    )
        return inserted

    def delete_observed_before(self, cutoff: datetime) -> int:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM measurements WHERE observed_at < ?",
                (cutoff.astimezone(timezone.utc).isoformat(),),
            )
            return cursor.rowcount
