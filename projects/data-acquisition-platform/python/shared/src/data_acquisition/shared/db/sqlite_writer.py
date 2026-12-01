import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from data_acquisition.shared.db import SCHEMA_VERSION, legacy_schema_sql, schema_sql
from data_acquisition.shared.errors import (
    DeviceRegistrationConflict,
    MeasurementIdentityConflict,
    MeasurementPersistenceError,
    RecordIdentityConflict,
    SchemaVersionMismatch,
    SensorRegistrationConflict,
    StreamDefinitionConflict,
    StreamNotRegistered,
)
from data_acquisition.shared.measurements import Measurement
from data_acquisition.shared.records import (
    ArtifactRecord,
    EventRecord,
    ObservationRecord,
    StreamDefinition,
)

LOCAL_DEVICE_ID = "local:rpi-station"


class SQLiteRecordWriter:
    """The only SQLite record writer; creates the schema and records its version."""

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
            MeasurementPersistenceError,
            RecordIdentityConflict,
            SensorRegistrationConflict,
            StreamDefinitionConflict,
            StreamNotRegistered,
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
            tables = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if not tables:
                connection.executescript(
                    "BEGIN IMMEDIATE;\n"
                    + schema_sql()
                    + f"\nINSERT INTO schema_version (version) VALUES ({SCHEMA_VERSION});\nCOMMIT;"
                )
                return

            if "schema_version" in tables:
                row = connection.execute(
                    "SELECT version FROM schema_version"
                ).fetchone()
                version = int(row["version"]) if row else None
                if version == SCHEMA_VERSION:
                    connection.executescript(schema_sql())
                    return
                if version == 5:
                    connection.execute("BEGIN IMMEDIATE")
                    self._migrate_to_v6(connection)
                    connection.execute(
                        "UPDATE schema_version SET version = ?", (SCHEMA_VERSION,)
                    )
                    connection.commit()
                    connection.executescript(schema_sql())
                    return
                if version is not None and version not in (1, 2, 3, 4):
                    raise SchemaVersionMismatch(
                        f"Database schema version {version} does not match {SCHEMA_VERSION}"
                    )

            connection.executescript(legacy_schema_sql())
            row = connection.execute("SELECT version FROM schema_version").fetchone()
            connection.execute("BEGIN IMMEDIATE")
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
                connection.execute("UPDATE schema_version SET version = 4")
                version = 4
            if version == 4:
                self._migrate_to_v5(connection)
                connection.execute("UPDATE schema_version SET version = 5")
                version = 5
            if version == 5:
                self._migrate_to_v6(connection)
                connection.execute(
                    "UPDATE schema_version SET version = ?", (SCHEMA_VERSION,)
                )
                version = SCHEMA_VERSION
            if version != SCHEMA_VERSION:
                raise SchemaVersionMismatch(
                    f"Database schema version {version} does not match {SCHEMA_VERSION}"
                )
            connection.executescript(schema_sql())

    @staticmethod
    def _migrate_to_v4(connection: sqlite3.Connection) -> None:
        sensor_columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(sensors)")
        }
        if "display_name" not in sensor_columns:
            connection.execute("ALTER TABLE sensors ADD COLUMN display_name TEXT")

    @staticmethod
    def _migrate_to_v6(connection: sqlite3.Connection) -> None:
        node_columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(nodes)")
        }
        if "display_name" not in node_columns:
            connection.execute("ALTER TABLE nodes ADD COLUMN display_name TEXT")
        if "location_id" not in node_columns:
            connection.execute(
                "ALTER TABLE nodes ADD COLUMN location_id TEXT NOT NULL DEFAULT 'unassigned'"
            )

    @classmethod
    def _migrate_to_v5(cls, connection: sqlite3.Connection) -> None:
        connection.execute("ALTER TABLE devices RENAME TO _legacy_nodes")
        connection.execute("ALTER TABLE sensors RENAME TO _legacy_devices")
        connection.execute("ALTER TABLE measurements RENAME TO _legacy_measurements")

        statements = (
            """
            CREATE TABLE nodes (
                node_id TEXT PRIMARY KEY,
                source TEXT NOT NULL CHECK(source IN ('local', 'remote')),
                credential_hash TEXT UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
                last_contact_at TEXT
            )
            """,
            """
            CREATE TABLE devices (
                device_id TEXT PRIMARY KEY,
                node_id TEXT NOT NULL REFERENCES nodes(node_id),
                device_type TEXT NOT NULL,
                device_key TEXT,
                display_name TEXT,
                location_id TEXT NOT NULL DEFAULT 'unassigned',
                UNIQUE(node_id, device_key)
            )
            """,
            """
            CREATE TABLE streams (
                stream_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL REFERENCES devices(device_id),
                stream_key TEXT NOT NULL,
                value_type TEXT NOT NULL,
                unit TEXT NOT NULL DEFAULT '',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                UNIQUE(device_id, stream_key)
            )
            """,
            """
            CREATE TABLE observations (
                id TEXT PRIMARY KEY,
                stream_id TEXT NOT NULL REFERENCES streams(stream_id),
                observed_at TEXT NOT NULL,
                received_at TEXT NOT NULL,
                value_json TEXT NOT NULL,
                value_number REAL,
                quality TEXT NOT NULL,
                uncertainty REAL
            )
            """,
            """
            CREATE INDEX observations_stream_time
                ON observations (stream_id, observed_at DESC, id DESC)
            """,
        )
        for statement in statements:
            connection.execute(statement)

        for row in connection.execute("SELECT * FROM _legacy_nodes").fetchall():
            connection.execute(
                """
                INSERT INTO nodes
                    (node_id, source, credential_hash, enabled, last_contact_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    row["device_id"],
                    row["source"],
                    row["credential_hash"],
                    row["enabled"],
                    row["last_seen_at"],
                ),
            )

        for row in connection.execute("SELECT * FROM _legacy_devices").fetchall():
            connection.execute(
                """
                INSERT INTO devices
                    (device_id, node_id, device_type, device_key, display_name, location_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    row["sensor_id"],
                    row["device_id"],
                    row["sensor_type"],
                    row["device_sensor_key"],
                    row["display_name"],
                    row["location_id"],
                ),
            )

        for row in connection.execute("SELECT * FROM _legacy_measurements").fetchall():
            device_id = str(row["sensor_id"])
            stream_key = str(row["property_id"])
            stream_id = cls._stream_id(device_id, stream_key)
            unit = str(row["unit"])
            connection.execute(
                """
                INSERT OR IGNORE INTO streams
                    (stream_id, device_id, stream_key, value_type, unit)
                VALUES (?, ?, ?, 'number', ?)
                """,
                (stream_id, device_id, stream_key, unit),
            )
            connection.execute(
                """
                INSERT INTO observations
                    (id, stream_id, observed_at, received_at, value_json, value_number, quality, uncertainty)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    stream_id,
                    row["observed_at"],
                    row["created_at"],
                    json.dumps(float(row["value"]), allow_nan=False),
                    row["value"],
                    row["quality"],
                    row["uncertainty"],
                ),
            )

        connection.execute("DROP TABLE _legacy_measurements")
        connection.execute("DROP TABLE _legacy_devices")
        connection.execute("DROP TABLE _legacy_nodes")
        connection.execute("INSERT OR IGNORE INTO nodes (node_id, source) VALUES (?, 'local')", (LOCAL_DEVICE_ID,))

    @staticmethod
    def _stream_id(device_id: str, stream_key: str) -> str:
        return f"{device_id.encode('utf-8').hex().upper()}:{stream_key.encode('utf-8').hex().upper()}"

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
            cls._register_legacy_local_device(connection)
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
            "SELECT source FROM nodes WHERE node_id = ?", (LOCAL_DEVICE_ID,)
        ).fetchone()
        if existing and existing["source"] != "local":
            raise DeviceRegistrationConflict(
                f"Device id {LOCAL_DEVICE_ID!r} is reserved for the Raspberry Pi"
            )
        connection.execute(
            "INSERT OR IGNORE INTO nodes (node_id, source) VALUES (?, 'local')",
            (LOCAL_DEVICE_ID,),
        )

    @staticmethod
    def _register_legacy_local_device(connection: sqlite3.Connection) -> None:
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

    def register_node(
        self,
        node_id: str,
        source: str,
        credential_hash: str | None = None,
    ) -> None:
        if not node_id or node_id != node_id.strip():
            raise DeviceRegistrationConflict("Node id must be non-empty with no surrounding whitespace")
        if source not in ("local", "remote"):
            raise DeviceRegistrationConflict(f"Unsupported node source {source!r}")
        if source == "local" and credential_hash is not None:
            raise DeviceRegistrationConflict("Local nodes do not use remote credentials")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT source, credential_hash FROM nodes WHERE node_id = ?",
                (node_id,),
            ).fetchone()
            if existing and (
                existing["source"] != source
                or (
                    credential_hash is not None
                    and existing["credential_hash"] not in (None, credential_hash)
                )
            ):
                raise DeviceRegistrationConflict(
                    f"Node {node_id!r} is already registered with different identity"
                )
            if credential_hash is not None:
                owner = connection.execute(
                    "SELECT node_id FROM nodes WHERE credential_hash = ?",
                    (credential_hash,),
                ).fetchone()
                if owner and owner["node_id"] != node_id:
                    raise DeviceRegistrationConflict("Remote credential is already assigned")
            connection.execute(
                """
                INSERT INTO nodes (node_id, source, credential_hash)
                VALUES (?, ?, ?)
                ON CONFLICT(node_id) DO NOTHING
                """,
                (node_id, source, credential_hash),
            )
            if credential_hash is not None:
                connection.execute(
                    """
                    UPDATE nodes SET credential_hash = ?
                    WHERE node_id = ? AND credential_hash IS NULL
                    """,
                    (credential_hash, node_id),
                )

    def register_device(
        self,
        device_id: str,
        node_id: str,
        device_type: str,
        device_key: str | None = None,
        display_name: str | None = None,
        location_id: str | None = None,
    ) -> None:
        if (
            not device_id
            or device_id != device_id.strip()
            or not device_type
            or device_type != device_type.strip()
            or (device_key is not None and (not device_key or device_key != device_key.strip()))
        ):
            raise DeviceRegistrationConflict("Device identifiers and type must be non-empty and trimmed")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._register_device(
                connection,
                device_id,
                node_id,
                device_type,
                device_key,
                display_name,
                location_id,
            )

    @staticmethod
    def _register_device(
        connection: sqlite3.Connection,
        device_id: str,
        node_id: str,
        device_type: str,
        device_key: str | None,
        display_name: str | None,
        location_id: str | None,
    ) -> None:
        if connection.execute(
            "SELECT 1 FROM nodes WHERE node_id = ?", (node_id,)
        ).fetchone() is None:
            raise DeviceRegistrationConflict(f"Node {node_id!r} is not registered")
        existing = connection.execute(
            """
            SELECT node_id, device_type, device_key
            FROM devices WHERE device_id = ?
            """,
            (device_id,),
        ).fetchone()
        if existing and tuple(existing) != (node_id, device_type, device_key):
            raise DeviceRegistrationConflict(
                f"Device {device_id!r} is already registered with different identity"
            )
        connection.execute(
            """
            INSERT OR IGNORE INTO devices
                (device_id, node_id, device_type, device_key, display_name, location_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                device_id,
                node_id,
                device_type,
                device_key,
                display_name,
                location_id if location_id is not None else "unassigned",
            ),
        )
        if display_name is not None:
            connection.execute(
                "UPDATE devices SET display_name = ? WHERE device_id = ?",
                (display_name, device_id),
            )
        if location_id is not None:
            connection.execute(
                "UPDATE devices SET location_id = ? WHERE device_id = ?",
                (location_id, device_id),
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
            self._register_device(
                connection,
                sensor_id,
                LOCAL_DEVICE_ID,
                sensor_type,
                None,
                display_name,
                location_id,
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
                "SELECT source FROM nodes WHERE node_id = ?", (device_id,)
            ).fetchone()
            if existing_device and existing_device["source"] != "remote":
                raise DeviceRegistrationConflict(
                    f"Device {device_id!r} is already registered as a local device"
                )
            credential_owner = connection.execute(
                "SELECT node_id FROM nodes WHERE credential_hash = ?",
                (credential_hash,),
            ).fetchone()
            if credential_owner and credential_owner["node_id"] != device_id:
                raise DeviceRegistrationConflict("Remote credential is already assigned")

            if existing_device is None:
                connection.execute(
                    """
                    INSERT INTO nodes
                        (node_id, source, credential_hash, enabled, last_contact_at)
                    VALUES (?, 'remote', ?, 1, NULL)
                    """,
                    (device_id, credential_hash),
                )
            else:
                connection.execute(
                    """
                    UPDATE nodes
                    SET credential_hash = ?, enabled = 1, last_contact_at = NULL
                    WHERE node_id = ?
                    """,
                    (credential_hash, device_id),
                )

            registered_sensors: list[tuple[str, str]] = []
            for sensor_key, sensor_type in sensors:
                existing_sensor = connection.execute(
                    """
                    SELECT device_id, device_type
                    FROM devices
                    WHERE node_id = ? AND device_key = ?
                    """,
                    (device_id, sensor_key),
                ).fetchone()
                if existing_sensor:
                    if existing_sensor["device_type"] != sensor_type:
                        raise SensorRegistrationConflict(
                            f"Sensor key {sensor_key!r} is already registered with a different type"
                        )
                    sensor_id = str(existing_sensor["device_id"])
                else:
                    sensor_id = str(uuid4())
                    connection.execute(
                        """
                        INSERT INTO devices
                            (device_id, node_id, device_type, device_key, display_name)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (sensor_id, device_id, sensor_type, sensor_key, sensor_key),
                    )
                registered_sensors.append((sensor_key, sensor_id))

            return registered_sensors

    def authenticate_remote_device(self, credential_hash: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT node_id
                FROM nodes
                WHERE credential_hash = ? AND source = 'remote' AND enabled = 1
                """,
                (credential_hash,),
            ).fetchone()
            if row is None:
                return None
            return str(row["node_id"])

    def has_remote_devices(self) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM nodes
                WHERE source = 'remote' AND enabled = 1 LIMIT 1
                """
            ).fetchone()
        return row is not None

    def list_remote_devices(self) -> list[tuple[str, bool, str | None]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT node_id, enabled, last_contact_at
                FROM nodes
                WHERE source = 'remote'
                ORDER BY node_id
                """
            ).fetchall()
        return [
            (
                str(row["node_id"]),
                bool(row["enabled"]),
                str(row["last_contact_at"]) if row["last_contact_at"] is not None else None,
            )
            for row in rows
        ]

    def list_sensors(self) -> list[tuple[str, str | None, str, str, str, str]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT d.device_id, d.display_name, d.device_type, d.node_id, n.source, d.location_id
                FROM devices AS d
                JOIN nodes AS n USING (node_id)
                ORDER BY d.device_id
                """
            ).fetchall()
        return [
            (
                str(row["device_id"]),
                str(row["display_name"]) if row["display_name"] is not None else None,
                str(row["device_type"]),
                str(row["node_id"]),
                str(row["source"]),
                str(row["location_id"]),
            )
            for row in rows
        ]

    def revoke_remote_device(self, device_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE nodes SET enabled = 0
                WHERE node_id = ? AND source = 'remote' AND enabled = 1
                """,
                (device_id,),
            )
            return cursor.rowcount > 0

    def set_sensor_location(self, sensor_id: str, location_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE devices SET location_id = ? WHERE device_id = ?",
                (location_id, sensor_id),
            )
            return cursor.rowcount > 0

    def set_sensor_name(self, sensor_id: str, display_name: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE devices SET display_name = ? WHERE device_id = ?",
                (display_name, sensor_id),
            )
            return cursor.rowcount > 0

    def sensor_type(self, sensor_id: str, device_id: str | None = None) -> str | None:
        with self._connection() as connection:
            if device_id is None:
                row = connection.execute(
                    "SELECT device_type FROM devices WHERE device_id = ?",
                    (sensor_id,),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT device_type FROM devices
                    WHERE device_id = ? AND node_id = ?
                    """,
                    (sensor_id, device_id),
                ).fetchone()
        return str(row["device_type"]) if row else None

    def register_stream(self, stream: StreamDefinition) -> None:
        with self._connection() as connection:
            self._register_stream(connection, stream)

    def save_observation(self, observation: ObservationRecord) -> bool:
        with self._connection() as connection:
            return self._insert_observation(connection, observation)

    def save_event(self, event: EventRecord) -> bool:
        with self._connection() as connection:
            node_id = self._resolve_node(connection, event.node_id, event.device_id)
            payload = json.dumps(event.payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
            values = (
                str(event.event_id),
                node_id,
                event.device_id,
                event.event_type,
                event.occurred_at.astimezone(timezone.utc).isoformat(),
                event.received_at.astimezone(timezone.utc).isoformat(),
                event.schema_version,
                payload,
            )
            cursor = connection.execute(
                """
                INSERT INTO events
                    (event_id, node_id, device_id, event_type, occurred_at, received_at,
                     schema_version, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO NOTHING
                """,
                values,
            )
            if not cursor.rowcount:
                existing = connection.execute(
                    """
                    SELECT node_id, device_id, event_type, occurred_at, schema_version, payload_json
                    FROM events WHERE event_id = ?
                    """,
                    (values[0],),
                ).fetchone()
                if existing is None or tuple(existing) != (
                    values[1], values[2], values[3], values[4], values[6], values[7]
                ):
                    raise RecordIdentityConflict(
                        f"Event id {values[0]!r} already exists with different contents"
                    )
            if node_id is not None:
                self._touch_node(connection, node_id, event.received_at)
            return bool(cursor.rowcount)

    def save_artifact(self, artifact: ArtifactRecord) -> bool:
        with self._connection() as connection:
            node_id = self._resolve_node(connection, artifact.node_id, artifact.device_id)
            stream_id: str | None = None
            if artifact.stream_key is not None:
                if artifact.device_id is None:
                    raise MeasurementPersistenceError(
                        "An artifact stream requires a device_id"
                    )
                stream_id = self._stream_id(artifact.device_id, artifact.stream_key)
                if connection.execute(
                    "SELECT 1 FROM streams WHERE stream_id = ?", (stream_id,)
                ).fetchone() is None:
                    raise StreamNotRegistered(
                        f"Stream {artifact.stream_key!r} is not registered for device {artifact.device_id!r}"
                    )

            metadata = json.dumps(
                artifact.metadata, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
            values = (
                str(artifact.artifact_id),
                node_id,
                artifact.device_id,
                stream_id,
                artifact.media_type,
                artifact.uri,
                artifact.checksum_sha256,
                artifact.size_bytes,
                artifact.observed_at.astimezone(timezone.utc).isoformat(),
                artifact.received_at.astimezone(timezone.utc).isoformat(),
                metadata,
            )
            cursor = connection.execute(
                """
                INSERT INTO artifacts
                    (artifact_id, node_id, device_id, stream_id, media_type, uri,
                     checksum_sha256, size_bytes, observed_at, received_at, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(artifact_id) DO NOTHING
                """,
                values,
            )
            if not cursor.rowcount:
                existing = connection.execute(
                    """
                    SELECT node_id, device_id, stream_id, media_type, uri, checksum_sha256,
                           size_bytes, observed_at, metadata_json
                    FROM artifacts WHERE artifact_id = ?
                    """,
                    (values[0],),
                ).fetchone()
                if existing is None or tuple(existing) != (
                    values[1], values[2], values[3], values[4], values[5], values[6],
                    values[7], values[8], values[10]
                ):
                    raise RecordIdentityConflict(
                        f"Artifact id {values[0]!r} already exists with different contents"
                    )
            if node_id is not None:
                self._touch_node(connection, node_id, artifact.received_at)
            return bool(cursor.rowcount)

    @classmethod
    def _register_stream(
        cls, connection: sqlite3.Connection, stream: StreamDefinition
    ) -> str:
        stream_id = cls._stream_id(stream.device_id, stream.stream_key)
        metadata = json.dumps(
            stream.metadata, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO streams
                (stream_id, device_id, stream_key, value_type, unit, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                stream_id,
                stream.device_id,
                stream.stream_key,
                stream.value_type,
                stream.unit,
                metadata,
            ),
        )
        existing = connection.execute(
            """
            SELECT value_type, unit, metadata_json
            FROM streams WHERE stream_id = ?
            """,
            (stream_id,),
        ).fetchone()
        if existing is None or tuple(existing) != (
            stream.value_type,
            stream.unit,
            metadata,
        ):
            raise StreamDefinitionConflict(
                f"Stream {stream.stream_key!r} already has a different definition"
            )
        return stream_id

    @classmethod
    def _insert_observation(
        cls, connection: sqlite3.Connection, observation: ObservationRecord
    ) -> bool:
        stream_id = cls._stream_id(observation.device_id, observation.stream_key)
        stream = connection.execute(
            "SELECT value_type FROM streams WHERE stream_id = ?", (stream_id,)
        ).fetchone()
        if stream is None:
            raise StreamNotRegistered(
                f"Stream {observation.stream_key!r} is not registered for device {observation.device_id!r}"
            )

        value = observation.value
        value_type = str(stream["value_type"])
        if not cls._value_matches_type(value, value_type):
            raise StreamDefinitionConflict(
                f"Value does not match the {value_type!r} type of stream {observation.stream_key!r}"
            )
        value_json = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        value_number = (
            float(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            else None
        )
        values = (
            str(observation.id),
            stream_id,
            observation.observed_at.astimezone(timezone.utc).isoformat(),
            observation.received_at.astimezone(timezone.utc).isoformat(),
            value_json,
            value_number,
            observation.quality,
            observation.uncertainty,
        )
        cursor = connection.execute(
            """
            INSERT INTO observations
                (id, stream_id, observed_at, received_at, value_json, value_number, quality, uncertainty)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            values,
        )
        if not cursor.rowcount:
            existing = connection.execute(
                """
                SELECT stream_id, observed_at, value_json, value_number, quality, uncertainty
                FROM observations WHERE id = ?
                """,
                (values[0],),
            ).fetchone()
            if existing is None or tuple(existing) != (
                values[1], values[2], values[4], values[5], values[6], values[7]
            ):
                raise MeasurementIdentityConflict(
                    f"Observation id {values[0]!r} already exists with different contents"
                )
        row = connection.execute(
            "SELECT node_id FROM devices WHERE device_id = ?", (observation.device_id,)
        ).fetchone()
        if row is not None:
            cls._touch_node(connection, str(row["node_id"]), observation.received_at)
        return bool(cursor.rowcount)

    @staticmethod
    def _value_matches_type(value: object, value_type: str) -> bool:
        if value_type == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if value_type == "string":
            return isinstance(value, str)
        if value_type == "boolean":
            return isinstance(value, bool)
        return value_type == "json"

    @staticmethod
    def _resolve_node(
        connection: sqlite3.Connection, node_id: str | None, device_id: str | None
    ) -> str | None:
        if device_id is None:
            if node_id is not None and connection.execute(
                "SELECT 1 FROM nodes WHERE node_id = ?", (node_id,)
            ).fetchone() is None:
                raise MeasurementPersistenceError(f"Unknown node {node_id!r}")
            return node_id
        row = connection.execute(
            "SELECT node_id FROM devices WHERE device_id = ?", (device_id,)
        ).fetchone()
        if row is None:
            raise MeasurementPersistenceError(f"Unknown device {device_id!r}")
        owner_node = str(row["node_id"])
        if node_id is not None and node_id != owner_node:
            raise MeasurementPersistenceError(
                f"Device {device_id!r} is not registered to node {node_id!r}"
            )
        return owner_node

    @staticmethod
    def _touch_node(
        connection: sqlite3.Connection, node_id: str, received_at: datetime
    ) -> None:
        connection.execute(
            """
            UPDATE nodes SET last_contact_at = ?
            WHERE node_id = ?
            """,
            (received_at.astimezone(timezone.utc).isoformat(), node_id),
        )

    def save(self, measurement: Measurement) -> UUID:
        self.save_many([measurement])
        return measurement.id

    def save_many(self, measurements: list[Measurement]) -> int:
        inserted = 0
        with self._connection() as connection:
            for item in measurements:
                stream_id = self._stream_id(item.sensor_id, item.property_id)
                connection.execute(
                    """
                    INSERT OR IGNORE INTO streams
                        (stream_id, device_id, stream_key, value_type, unit)
                    VALUES (?, ?, ?, 'number', ?)
                    """,
                    (stream_id, item.sensor_id, item.property_id, item.unit),
                )
                stream = connection.execute(
                    "SELECT value_type, unit FROM streams WHERE stream_id = ?",
                    (stream_id,),
                ).fetchone()
                if stream is None or stream["value_type"] != "number" or stream["unit"] != item.unit:
                    raise MeasurementPersistenceError(
                        f"Stream {item.property_id!r} has an incompatible type or unit"
                    )

                row = (
                    str(item.id),
                    stream_id,
                    item.observed_at.astimezone(timezone.utc).isoformat(),
                    item.created_at.astimezone(timezone.utc).isoformat(),
                    json.dumps(item.value, allow_nan=False),
                    item.value,
                    item.quality.value,
                    item.uncertainty,
                )
                cursor = connection.execute(
                    """
                    INSERT INTO observations
                        (id, stream_id, observed_at, received_at, value_json, value_number, quality, uncertainty)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO NOTHING
                    """,
                    row,
                )
                if cursor.rowcount:
                    inserted += 1
                    continue
                existing = connection.execute(
                    """
                    SELECT stream_id, observed_at, value_json, value_number, quality, uncertainty
                    FROM observations WHERE id = ?
                    """,
                    (row[0],),
                ).fetchone()
                if existing is None or tuple(existing) != (row[1], row[2], row[4], row[5], row[6], row[7]):
                    raise MeasurementIdentityConflict(
                        f"Measurement id {row[0]!r} already exists with different contents"
                    )
            if measurements:
                received_at = datetime.now(timezone.utc).isoformat()
                for sensor_id in {item.sensor_id for item in measurements}:
                    connection.execute(
                        """
                        UPDATE nodes
                        SET last_contact_at = ?
                        WHERE node_id = (SELECT node_id FROM devices WHERE device_id = ?)
                        """,
                        (received_at, sensor_id),
                    )
        return inserted

    def delete_observed_before(self, cutoff: datetime) -> int:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM observations WHERE observed_at < ?",
                (cutoff.astimezone(timezone.utc).isoformat(),),
            )
            return cursor.rowcount


SQLiteMeasurementWriter = SQLiteRecordWriter
