import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from data_acquisition.shared.db import SCHEMA_VERSION, legacy_schema_sql, schema_sql
from data_acquisition.shared.errors import (
    NodeRegistrationConflict,
    RecordIdentityConflict,
    RecordPersistenceError,
    SchemaVersionMismatch,
    InstrumentRegistrationConflict,
    StreamDefinitionConflict,
    StreamNotRegistered,
)
from data_acquisition.shared.records import (
    ArtifactRecord,
    EventRecord,
    LOCAL_NODE_ID,
    ObservationRecord,
    StreamDefinition,
    StreamSpecification,
)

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
            raise RecordPersistenceError("SQLite record operation failed") from error
        except (
            NodeRegistrationConflict,
            RecordIdentityConflict,
            RecordPersistenceError,
            InstrumentRegistrationConflict,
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
                if version == 6:
                    connection.execute("BEGIN IMMEDIATE")
                    self._migrate_to_v7(connection)
                    self._migrate_to_v8(connection)
                    connection.execute(
                        "UPDATE schema_version SET version = ?", (SCHEMA_VERSION,)
                    )
                    connection.commit()
                    connection.executescript(schema_sql())
                    return
                if version == 5:
                    connection.execute("BEGIN IMMEDIATE")
                    self._migrate_to_v6(connection)
                    self._migrate_to_v7(connection)
                    self._migrate_to_v8(connection)
                    connection.execute(
                        "UPDATE schema_version SET version = ?", (SCHEMA_VERSION,)
                    )
                    connection.commit()
                    connection.executescript(schema_sql())
                    return
                if version == 7:
                    connection.execute("BEGIN IMMEDIATE")
                    self._migrate_to_v8(connection)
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
                self._migrate_to_v7(connection)
                self._migrate_to_v8(connection)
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

    @staticmethod
    def _migrate_to_v7(connection: sqlite3.Connection) -> None:
        tables = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        connection.execute("DROP TRIGGER IF EXISTS sensors_legacy_insert")
        connection.execute("DROP TRIGGER IF EXISTS sensors_legacy_update")
        connection.execute("DROP TRIGGER IF EXISTS measurements_legacy_insert")
        connection.execute("DROP VIEW IF EXISTS sensors")
        connection.execute("DROP VIEW IF EXISTS measurements")
        connection.execute("DROP INDEX IF EXISTS artifacts_device_time")
        if "devices" in tables:
            connection.execute("ALTER TABLE devices RENAME TO instruments")
            connection.execute("ALTER TABLE instruments RENAME COLUMN device_id TO instrument_id")
            connection.execute("ALTER TABLE instruments RENAME COLUMN device_type TO instrument_type")
            connection.execute("ALTER TABLE instruments RENAME COLUMN device_key TO instrument_key")
        if "streams" in tables:
            connection.execute("ALTER TABLE streams RENAME COLUMN device_id TO instrument_id")
        if "events" in tables:
            connection.execute("ALTER TABLE events RENAME COLUMN device_id TO instrument_id")
        if "artifacts" in tables:
            connection.execute("ALTER TABLE artifacts RENAME COLUMN device_id TO instrument_id")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS artifacts_instrument_time "
                "ON artifacts (instrument_id, observed_at DESC, artifact_id DESC)"
            )

    @classmethod
    def _migrate_to_v8(cls, connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            """
            SELECT stream_id, instrument_id, stream_key, value_type, unit, metadata_json
            FROM streams
            """
        ).fetchall()
        remapped: dict[str, str] = {}
        definitions: dict[str, tuple[str, str, str, str, str]] = {}
        for row in rows:
            instrument_id = str(row["instrument_id"])
            stream_key = str(row["stream_key"])
            prefix = "urn:weather-station:property:"
            if stream_key.startswith(prefix):
                stream_key = stream_key[len(prefix):]
            new_id = cls._stream_id(instrument_id, stream_key)
            definition = (
                instrument_id,
                stream_key,
                str(row["value_type"]),
                str(row["unit"]),
                str(row["metadata_json"]),
            )
            previous = definitions.get(new_id)
            if previous is not None and previous != definition:
                raise StreamDefinitionConflict(
                    f"Stream {stream_key!r} has conflicting definitions during migration"
                )
            definitions[new_id] = definition
            remapped[str(row["stream_id"])] = new_id

        for stream_id, definition in definitions.items():
            connection.execute(
                """
                INSERT OR IGNORE INTO streams
                    (stream_id, instrument_id, stream_key, value_type, unit, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (stream_id, *definition),
            )
            existing = connection.execute(
                """
                SELECT instrument_id, stream_key, value_type, unit, metadata_json
                FROM streams WHERE stream_id = ?
                """,
                (stream_id,),
            ).fetchone()
            if existing is None or tuple(existing) != definition:
                raise StreamDefinitionConflict(
                    f"Stream {definition[1]!r} has conflicting definitions during migration"
                )

        for old_id, new_id in remapped.items():
            if old_id == new_id:
                continue
            connection.execute(
                "UPDATE observations SET stream_id = ? WHERE stream_id = ?",
                (new_id, old_id),
            )
            if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'artifacts'"
            ).fetchone():
                connection.execute(
                    "UPDATE artifacts SET stream_id = ? WHERE stream_id = ?",
                    (new_id, old_id),
                )
        obsolete_ids = set(remapped) - set(definitions)
        if obsolete_ids:
            placeholders = ",".join("?" for _ in obsolete_ids)
            connection.execute(
                f"DELETE FROM streams WHERE stream_id IN ({placeholders})",
                tuple(obsolete_ids),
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
        connection.execute("INSERT OR IGNORE INTO nodes (node_id, source) VALUES (?, 'local')", (LOCAL_NODE_ID,))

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
                (LOCAL_NODE_ID,),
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
                    raise NodeRegistrationConflict(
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
    def _register_legacy_local_device(connection: sqlite3.Connection) -> None:
        existing = connection.execute(
            "SELECT source FROM devices WHERE device_id = ?", (LOCAL_NODE_ID,)
        ).fetchone()
        if existing and existing["source"] != "local":
            raise NodeRegistrationConflict(
                f"Device id {LOCAL_NODE_ID!r} is reserved for the Raspberry Pi"
            )
        connection.execute(
            "INSERT OR IGNORE INTO devices (device_id, source) VALUES (?, 'local')",
            (LOCAL_NODE_ID,),
        )

    def register_node(
        self,
        node_id: str,
        source: str,
        credential_hash: str | None = None,
    ) -> None:
        if not node_id or node_id != node_id.strip():
            raise NodeRegistrationConflict("Node id must be non-empty with no surrounding whitespace")
        if source not in ("local", "remote"):
            raise NodeRegistrationConflict(f"Unsupported node source {source!r}")
        if source == "local" and credential_hash is not None:
            raise NodeRegistrationConflict("Local nodes do not use remote credentials")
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
                raise NodeRegistrationConflict(
                    f"Node {node_id!r} is already registered with different identity"
                )
            if credential_hash is not None:
                owner = connection.execute(
                    "SELECT node_id FROM nodes WHERE credential_hash = ?",
                    (credential_hash,),
                ).fetchone()
                if owner and owner["node_id"] != node_id:
                    raise NodeRegistrationConflict("Remote credential is already assigned")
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

    def register_instrument(
        self,
        instrument_id: str,
        node_id: str,
        instrument_type: str,
        instrument_key: str | None = None,
        display_name: str | None = None,
        location_id: str | None = None,
    ) -> None:
        if (
            not instrument_id
            or instrument_id != instrument_id.strip()
            or not instrument_type
            or instrument_type != instrument_type.strip()
            or (
                instrument_key is not None
                and (not instrument_key or instrument_key != instrument_key.strip())
            )
        ):
            raise NodeRegistrationConflict(
                "Instrument identifiers and type must be non-empty and trimmed"
            )
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._register_instrument(
                connection,
                instrument_id,
                node_id,
                instrument_type,
                instrument_key,
                display_name,
                location_id,
            )

    @staticmethod
    def _register_instrument(
        connection: sqlite3.Connection,
        instrument_id: str,
        node_id: str,
        instrument_type: str,
        instrument_key: str | None,
        display_name: str | None,
        location_id: str | None,
    ) -> None:
        if connection.execute(
            "SELECT 1 FROM nodes WHERE node_id = ?", (node_id,)
        ).fetchone() is None:
            raise NodeRegistrationConflict(f"Node {node_id!r} is not registered")
        existing = connection.execute(
            """
            SELECT node_id, instrument_type, instrument_key
            FROM instruments WHERE instrument_id = ?
            """,
            (instrument_id,),
        ).fetchone()
        if existing and tuple(existing) != (node_id, instrument_type, instrument_key):
            raise NodeRegistrationConflict(
                f"Instrument {instrument_id!r} is already registered with different identity"
            )
        connection.execute(
            """
            INSERT OR IGNORE INTO instruments
                (instrument_id, node_id, instrument_type, instrument_key, display_name, location_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                instrument_id,
                node_id,
                instrument_type,
                instrument_key,
                display_name,
                location_id if location_id is not None else "unassigned",
            ),
        )
        if display_name is not None:
            connection.execute(
                "UPDATE instruments SET display_name = ? WHERE instrument_id = ?",
                (display_name, instrument_id),
            )
        if location_id is not None:
            connection.execute(
                "UPDATE instruments SET location_id = ? WHERE instrument_id = ?",
                (location_id, instrument_id),
            )

    def enroll_remote_node(
        self,
        node_id: str,
        instruments: list[tuple[str, str, list[StreamSpecification]]],
        credential_hash: str,
    ) -> list[tuple[str, str]]:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing_node = connection.execute(
                "SELECT source FROM nodes WHERE node_id = ?", (node_id,)
            ).fetchone()
            if existing_node and existing_node["source"] != "remote":
                raise NodeRegistrationConflict(
                    f"Node {node_id!r} is already registered as a local node"
                )
            credential_owner = connection.execute(
                "SELECT node_id FROM nodes WHERE credential_hash = ?",
                (credential_hash,),
            ).fetchone()
            if credential_owner and credential_owner["node_id"] != node_id:
                raise NodeRegistrationConflict("Remote credential is already assigned")

            now = datetime.now(timezone.utc).isoformat()
            if existing_node is None:
                connection.execute(
                    """
                    INSERT INTO nodes
                        (node_id, source, credential_hash, enabled, last_contact_at)
                    VALUES (?, 'remote', ?, 1, ?)
                    """,
                    (node_id, credential_hash, now),
                )
            else:
                connection.execute(
                    """
                    UPDATE nodes
                    SET credential_hash = ?, enabled = 1, last_contact_at = ?
                    WHERE node_id = ?
                    """,
                    (credential_hash, now, node_id),
                )

            registered_instruments: list[tuple[str, str]] = []
            for instrument_key, instrument_type, streams in instruments:
                existing_instrument = connection.execute(
                    """
                    SELECT instrument_id, instrument_type
                    FROM instruments
                    WHERE node_id = ? AND instrument_key = ?
                    """,
                    (node_id, instrument_key),
                ).fetchone()
                if existing_instrument:
                    if existing_instrument["instrument_type"] != instrument_type:
                        raise InstrumentRegistrationConflict(
                            f"Instrument key {instrument_key!r} is already registered "
                            "with a different type"
                        )
                    instrument_id = str(existing_instrument["instrument_id"])
                else:
                    instrument_id = str(uuid4())
                    connection.execute(
                        """
                        INSERT INTO instruments
                            (instrument_id, node_id, instrument_type, instrument_key, display_name)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (instrument_id, node_id, instrument_type, instrument_key, instrument_key),
                    )
                for stream in streams:
                    self._register_stream(
                        connection,
                        StreamDefinition(
                            instrument_id=instrument_id, **stream.model_dump()
                        ),
                    )
                registered_instruments.append((instrument_key, instrument_id))

            return registered_instruments

    def authenticate_node(self, credential_hash: str) -> str | None:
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

    def has_enabled_remote_nodes(self) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM nodes
                WHERE source = 'remote' AND enabled = 1 LIMIT 1
                """
            ).fetchone()
        return row is not None

    def list_remote_nodes(self) -> list[tuple[str, bool, str | None]]:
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

    def list_instruments(self) -> list[tuple[str, str | None, str, str, str, str]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT i.instrument_id, i.display_name, i.instrument_type, i.node_id, n.source, i.location_id
                FROM instruments AS i
                JOIN nodes AS n USING (node_id)
                ORDER BY i.instrument_id
                """
            ).fetchall()
        return [
            (
                str(row["instrument_id"]),
                str(row["display_name"]) if row["display_name"] is not None else None,
                str(row["instrument_type"]),
                str(row["node_id"]),
                str(row["source"]),
                str(row["location_id"]),
            )
            for row in rows
        ]

    def disable_remote_node(self, node_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE nodes SET enabled = 0
                WHERE node_id = ? AND source = 'remote' AND enabled = 1
                """,
                (node_id,),
            )
            return cursor.rowcount > 0

    def set_instrument_location(self, instrument_id: str, location_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE instruments SET location_id = ? WHERE instrument_id = ?",
                (location_id, instrument_id),
            )
            return cursor.rowcount > 0

    def set_instrument_name(self, instrument_id: str, display_name: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE instruments SET display_name = ? WHERE instrument_id = ?",
                (display_name, instrument_id),
            )
            return cursor.rowcount > 0

    def instrument_type(self, instrument_id: str, node_id: str | None = None) -> str | None:
        with self._connection() as connection:
            if node_id is None:
                row = connection.execute(
                    "SELECT instrument_type FROM instruments WHERE instrument_id = ?",
                    (instrument_id,),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT instrument_type FROM instruments
                    WHERE instrument_id = ? AND node_id = ?
                    """,
                    (instrument_id, node_id),
                ).fetchone()
        return str(row["instrument_type"]) if row else None

    def register_stream(self, stream: StreamDefinition) -> None:
        with self._connection() as connection:
            self._register_stream(connection, stream)

    def save_observation(self, observation: ObservationRecord) -> bool:
        with self._connection() as connection:
            return self._insert_observation(connection, observation)

    def save_observations(
        self, observations: list[ObservationRecord], node_id: str | None = None
    ) -> int:
        inserted = 0
        with self._connection() as connection:
            for observation in observations:
                if node_id is not None:
                    row = connection.execute(
                        "SELECT node_id FROM instruments WHERE instrument_id = ?",
                        (observation.instrument_id,),
                    ).fetchone()
                    if row is None or str(row["node_id"]) != node_id:
                        raise RecordPersistenceError(
                            f"Instrument {observation.instrument_id!r} is not registered "
                            f"to node {node_id!r}"
                        )
                inserted += int(self._insert_observation(connection, observation))
        return inserted

    def save_event(self, event: EventRecord) -> bool:
        with self._connection() as connection:
            node_id = self._resolve_node(connection, event.node_id, event.instrument_id)
            payload = json.dumps(event.payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
            values = (
                str(event.event_id),
                node_id,
                event.instrument_id,
                event.event_type,
                event.occurred_at.astimezone(timezone.utc).isoformat(),
                event.received_at.astimezone(timezone.utc).isoformat(),
                event.schema_version,
                payload,
            )
            cursor = connection.execute(
                """
                INSERT INTO events
                    (event_id, node_id, instrument_id, event_type, occurred_at, received_at,
                     schema_version, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO NOTHING
                """,
                values,
            )
            if not cursor.rowcount:
                existing = connection.execute(
                    """
                    SELECT node_id, instrument_id, event_type, occurred_at, schema_version, payload_json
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
            node_id = self._resolve_node(connection, artifact.node_id, artifact.instrument_id)
            stream_id: str | None = None
            if artifact.stream_key is not None:
                if artifact.instrument_id is None:
                    raise RecordPersistenceError(
                        "An artifact stream requires an instrument_id"
                    )
                stream_id = self._stream_id(artifact.instrument_id, artifact.stream_key)
                if connection.execute(
                    "SELECT 1 FROM streams WHERE stream_id = ?", (stream_id,)
                ).fetchone() is None:
                    raise StreamNotRegistered(
                        f"Stream {artifact.stream_key!r} is not registered for instrument {artifact.instrument_id!r}"
                    )

            metadata = json.dumps(
                artifact.metadata, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
            values = (
                str(artifact.artifact_id),
                node_id,
                artifact.instrument_id,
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
                    (artifact_id, node_id, instrument_id, stream_id, media_type, uri,
                     checksum_sha256, size_bytes, observed_at, received_at, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(artifact_id) DO NOTHING
                """,
                values,
            )
            if not cursor.rowcount:
                existing = connection.execute(
                    """
                    SELECT node_id, instrument_id, stream_id, media_type, uri, checksum_sha256,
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
        stream_id = cls._stream_id(stream.instrument_id, stream.stream_key)
        metadata = json.dumps(
            stream.metadata, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO streams
                (stream_id, instrument_id, stream_key, value_type, unit, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                stream_id,
                stream.instrument_id,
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
        if existing is None or (
            existing["value_type"] != stream.value_type
            or existing["unit"] != stream.unit
        ):
            raise StreamDefinitionConflict(
                f"Stream {stream.stream_key!r} already has a different definition"
            )
        if existing["metadata_json"] == "{}" and metadata != "{}":
            connection.execute(
                "UPDATE streams SET metadata_json = ? WHERE stream_id = ?",
                (metadata, stream_id),
            )
        elif existing["metadata_json"] != metadata:
            raise StreamDefinitionConflict(
                f"Stream {stream.stream_key!r} already has different metadata"
            )
        return stream_id

    @classmethod
    def _insert_observation(
        cls, connection: sqlite3.Connection, observation: ObservationRecord
    ) -> bool:
        stream_id = cls._stream_id(observation.instrument_id, observation.stream_key)
        stream = connection.execute(
            "SELECT value_type FROM streams WHERE stream_id = ?", (stream_id,)
        ).fetchone()
        if stream is None:
            raise StreamNotRegistered(
                f"Stream {observation.stream_key!r} is not registered for instrument {observation.instrument_id!r}"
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
                raise RecordIdentityConflict(
                    f"Observation id {values[0]!r} already exists with different contents"
                )
        row = connection.execute(
            "SELECT node_id FROM instruments WHERE instrument_id = ?", (observation.instrument_id,)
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
        connection: sqlite3.Connection, node_id: str | None, instrument_id: str | None
    ) -> str | None:
        if instrument_id is None:
            if node_id is not None and connection.execute(
                "SELECT 1 FROM nodes WHERE node_id = ?", (node_id,)
            ).fetchone() is None:
                raise RecordPersistenceError(f"Unknown node {node_id!r}")
            return node_id
        row = connection.execute(
            "SELECT node_id FROM instruments WHERE instrument_id = ?", (instrument_id,)
        ).fetchone()
        if row is None:
            raise RecordPersistenceError(f"Unknown instrument {instrument_id!r}")
        owner_node = str(row["node_id"])
        if node_id is not None and node_id != owner_node:
            raise RecordPersistenceError(
                f"Instrument {instrument_id!r} is not registered to node {node_id!r}"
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

    def delete_observed_before(self, cutoff: datetime) -> int:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM observations WHERE observed_at < ?",
                (cutoff.astimezone(timezone.utc).isoformat(),),
            )
            return cursor.rowcount
