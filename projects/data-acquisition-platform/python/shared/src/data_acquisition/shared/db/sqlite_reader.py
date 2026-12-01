import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from data_acquisition.shared.contracts import RegisteredSensor
from data_acquisition.shared.db import SCHEMA_VERSION
from data_acquisition.shared.errors import (
    DatabaseUnavailable,
    MeasurementPersistenceError,
    SchemaVersionMismatch,
)
from data_acquisition.shared.measurements import Measurement, MeasurementQuality, StoredMeasurement
from data_acquisition.shared.records import (
    ArtifactRecord,
    DeviceInfo,
    EventRecord,
    NodeInfo,
    ObservationRecord,
    StreamDefinition,
)
from data_acquisition.shared.registry import SENSOR_DEFINITIONS, get_property_definition


class SQLiteRecordReader:
    """Read-only access to SQLite records; the connection is always opened in mode=ro."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        if not self.database_path.exists():
            raise DatabaseUnavailable(
                f"No database at {self.database_path}. Start the acquisition service to create it."
            )
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                f"file:{self.database_path.resolve()}?mode=ro", uri=True, timeout=10
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout = 10000")
            self._check_schema(connection)
            yield connection
        except sqlite3.Error as error:
            raise MeasurementPersistenceError("SQLite measurement read failed") from error
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _check_schema(connection: sqlite3.Connection) -> None:
        row = connection.execute("SELECT version FROM schema_version").fetchone()
        version = int(row["version"]) if row else None
        if version != SCHEMA_VERSION:
            raise SchemaVersionMismatch(
                f"Database schema version {version} does not match supported version {SCHEMA_VERSION}"
            )

    def registered_sensors(self) -> list[RegisteredSensor]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT d.device_id AS sensor_id, d.device_type AS sensor_type, n.source,
                       d.node_id AS device_id, d.location_id, d.display_name,
                       n.enabled AS device_enabled,
                       COALESCE(
                           n.last_contact_at,
                           (
                               SELECT MAX(o.received_at)
                               FROM observations AS o
                               JOIN streams AS st USING (stream_id)
                               WHERE st.device_id = d.device_id
                           )
                       ) AS node_last_contact_at
                FROM devices AS d
                JOIN nodes AS n USING (node_id)
                ORDER BY d.device_id
                """
            ).fetchall()
        return [
            RegisteredSensor(
                sensor_id=str(row["sensor_id"]),
                sensor_type=str(row["sensor_type"]),
                source=str(row["source"]),
                device_id=str(row["device_id"]),
                location_id=str(row["location_id"]),
                device_enabled=bool(row["device_enabled"]),
                node_last_contact_at=(
                    datetime.fromisoformat(str(row["node_last_contact_at"]))
                    if row["node_last_contact_at"] is not None
                    else None
                ),
                display_name=(
                    str(row["display_name"]) if row["display_name"] is not None else None
                ),
            )
            for row in rows
            if str(row["sensor_type"]) in SENSOR_DEFINITIONS
        ]

    def sensor_type(self, sensor_id: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT device_type FROM devices WHERE device_id = ?",
                (sensor_id,),
            ).fetchone()
        sensor_type = str(row["device_type"]) if row else None
        return sensor_type if sensor_type in SENSOR_DEFINITIONS else None

    def latest(self) -> list[StoredMeasurement]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT o.id, o.received_at AS created_at, o.observed_at,
                       d.device_id AS sensor_id, st.stream_key AS property_id,
                       o.value_number AS value, st.unit, o.quality, o.uncertainty,
                       d.device_type AS sensor_type
                FROM observations AS o
                JOIN streams AS st USING (stream_id)
                JOIN devices AS d USING (device_id)
                WHERE st.value_type = 'number' AND o.id = (
                    SELECT candidate.id
                    FROM observations AS candidate
                    WHERE candidate.stream_id = o.stream_id
                    ORDER BY candidate.observed_at DESC, candidate.id DESC
                    LIMIT 1
                )
                ORDER BY d.device_id, st.stream_key
                """
            ).fetchall()
        return [self._decode(row) for row in rows if self._is_legacy_measurement(row)]

    def latest_before(self, cutoff: datetime) -> list[StoredMeasurement]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT o.id, o.received_at AS created_at, o.observed_at,
                       d.device_id AS sensor_id, st.stream_key AS property_id,
                       o.value_number AS value, st.unit, o.quality, o.uncertainty,
                       d.device_type AS sensor_type
                FROM observations AS o
                JOIN streams AS st USING (stream_id)
                JOIN devices AS d USING (device_id)
                WHERE st.value_type = 'number' AND o.id = (
                    SELECT candidate.id
                    FROM observations AS candidate
                    WHERE candidate.stream_id = o.stream_id
                      AND candidate.observed_at < ?
                    ORDER BY candidate.observed_at DESC, candidate.id DESC
                    LIMIT 1
                )
                ORDER BY d.device_id, st.stream_key
                """,
                (cutoff.astimezone(timezone.utc).isoformat(),),
            ).fetchall()
        return [self._decode(row) for row in rows if self._is_legacy_measurement(row)]

    def latest_for_sensor(self, sensor_id: str) -> list[StoredMeasurement]:
        return [item for item in self.latest() if item.measurement.sensor_id == sensor_id]

    def series(
        self,
        sensor_id: str,
        property_id: str,
        since: datetime,
        limit: int = 3000,
    ) -> list[StoredMeasurement]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM (
                    SELECT o.id, o.received_at AS created_at, o.observed_at,
                           d.device_id AS sensor_id, st.stream_key AS property_id,
                           o.value_number AS value, st.unit, o.quality, o.uncertainty,
                           d.device_type AS sensor_type
                    FROM observations AS o
                    JOIN streams AS st USING (stream_id)
                    JOIN devices AS d USING (device_id)
                    WHERE st.value_type = 'number'
                      AND d.device_id = ? AND st.stream_key = ? AND o.observed_at >= ?
                    ORDER BY o.observed_at DESC, o.id DESC
                    LIMIT ?
                )
                ORDER BY observed_at ASC, id ASC
                """,
                (
                    sensor_id,
                    property_id,
                    since.astimezone(timezone.utc).isoformat(),
                    limit,
                ),
            ).fetchall()
        return [self._decode(row) for row in rows if self._is_legacy_measurement(row)]

    def streams(self, device_id: str | None = None) -> list[StreamDefinition]:
        with self._connection() as connection:
            if device_id is None:
                rows = connection.execute(
                    """
                    SELECT device_id, stream_key, value_type, unit, metadata_json
                    FROM streams
                    ORDER BY device_id, stream_key
                    """
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT device_id, stream_key, value_type, unit, metadata_json
                    FROM streams WHERE device_id = ?
                    ORDER BY stream_key
                    """,
                    (device_id,),
                ).fetchall()
        return [
            StreamDefinition.model_validate(
                {
                    "device_id": row["device_id"],
                    "stream_key": row["stream_key"],
                    "value_type": row["value_type"],
                    "unit": row["unit"],
                    "metadata": json.loads(str(row["metadata_json"])),
                }
            )
            for row in rows
        ]

    def nodes(self) -> list[NodeInfo]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT n.node_id, n.source, n.enabled, n.display_name, n.location_id,
                       n.last_contact_at,
                       COUNT(d.device_id) AS device_count
                FROM nodes AS n
                LEFT JOIN devices AS d USING (node_id)
                GROUP BY n.node_id
                ORDER BY n.node_id
                """
            ).fetchall()
        return [
            NodeInfo.model_validate(
                {
                    "node_id": row["node_id"],
                    "source": row["source"],
                    "enabled": bool(row["enabled"]),
                    "display_name": row["display_name"],
                    "location_id": row["location_id"],
                    "last_contact_at": (
                        datetime.fromisoformat(str(row["last_contact_at"]))
                        if row["last_contact_at"] is not None
                        else None
                    ),
                    "device_count": int(row["device_count"]),
                }
            )
            for row in rows
        ]

    def devices(self) -> list[DeviceInfo]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT d.device_id, d.node_id, n.source, d.device_type, d.device_key,
                       d.display_name, d.location_id, n.enabled, n.last_contact_at,
                       MAX(o.observed_at) AS last_observed_at,
                       COUNT(DISTINCT s.stream_id) AS stream_count
                FROM devices AS d
                JOIN nodes AS n USING (node_id)
                LEFT JOIN streams AS s USING (device_id)
                LEFT JOIN observations AS o USING (stream_id)
                GROUP BY d.device_id
                ORDER BY COALESCE(d.display_name, d.device_id), d.device_id
                """
            ).fetchall()
        return [
            DeviceInfo.model_validate(
                {
                    "device_id": row["device_id"],
                    "node_id": row["node_id"],
                    "source": row["source"],
                    "device_type": row["device_type"],
                    "device_key": row["device_key"],
                    "display_name": row["display_name"],
                    "location_id": row["location_id"],
                    "enabled": bool(row["enabled"]),
                    "last_contact_at": (
                        datetime.fromisoformat(str(row["last_contact_at"]))
                        if row["last_contact_at"] is not None
                        else None
                    ),
                    "last_observed_at": (
                        datetime.fromisoformat(str(row["last_observed_at"]))
                        if row["last_observed_at"] is not None
                        else None
                    ),
                    "stream_count": int(row["stream_count"]),
                }
            )
            for row in rows
        ]

    def recent_observations(
        self, since: datetime | None = None, limit: int = 100
    ) -> list[ObservationRecord]:
        self._validate_limit(limit)
        query = """
            SELECT o.id, s.device_id, s.stream_key, o.observed_at, o.received_at,
                   o.value_json, o.quality, o.uncertainty
            FROM observations AS o
            JOIN streams AS s USING (stream_id)
        """
        parameters: list[object] = []
        if since is not None:
            query += " WHERE o.received_at >= ?"
            parameters.append(since.astimezone(timezone.utc).isoformat())
        query += " ORDER BY o.received_at DESC, o.id DESC LIMIT ?"
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._decode_observation(row) for row in rows]

    def observations(
        self,
        device_id: str,
        stream_key: str,
        since: datetime | None = None,
        limit: int = 3000,
    ) -> list[ObservationRecord]:
        self._validate_limit(limit)
        query = """
            SELECT o.id, s.device_id, s.stream_key, o.observed_at, o.received_at,
                   o.value_json, o.quality, o.uncertainty
            FROM observations AS o
            JOIN streams AS s USING (stream_id)
            WHERE s.device_id = ? AND s.stream_key = ?
        """
        parameters: list[object] = [device_id, stream_key]
        if since is not None:
            query += " AND o.observed_at >= ?"
            parameters.append(since.astimezone(timezone.utc).isoformat())
        query += " ORDER BY o.observed_at DESC, o.id DESC LIMIT ?"
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._decode_observation(row) for row in reversed(rows)]

    def events(
        self,
        since: datetime | None = None,
        event_type: str | None = None,
        limit: int = 3000,
    ) -> list[EventRecord]:
        self._validate_limit(limit)
        query = """
            SELECT event_id, node_id, device_id, event_type, occurred_at, received_at,
                   schema_version, payload_json
            FROM events
            WHERE 1 = 1
        """
        parameters: list[object] = []
        if since is not None:
            query += " AND occurred_at >= ?"
            parameters.append(since.astimezone(timezone.utc).isoformat())
        if event_type is not None:
            query += " AND event_type = ?"
            parameters.append(event_type)
        query += " ORDER BY occurred_at DESC, event_id DESC LIMIT ?"
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [
            EventRecord(
                event_id=UUID(str(row["event_id"])),
                node_id=str(row["node_id"]) if row["node_id"] is not None else None,
                device_id=str(row["device_id"]) if row["device_id"] is not None else None,
                event_type=str(row["event_type"]),
                occurred_at=datetime.fromisoformat(str(row["occurred_at"])),
                received_at=datetime.fromisoformat(str(row["received_at"])),
                schema_version=int(row["schema_version"]),
                payload=json.loads(str(row["payload_json"])),
            )
            for row in reversed(rows)
        ]

    def artifacts(
        self,
        device_id: str | None = None,
        since: datetime | None = None,
        limit: int = 3000,
    ) -> list[ArtifactRecord]:
        self._validate_limit(limit)
        query = """
            SELECT a.artifact_id, a.node_id, a.device_id, s.stream_key,
                   a.media_type, a.uri, a.checksum_sha256, a.size_bytes,
                   a.observed_at, a.received_at, a.metadata_json
            FROM artifacts AS a
            LEFT JOIN streams AS s USING (stream_id)
            WHERE 1 = 1
        """
        parameters: list[object] = []
        if device_id is not None:
            query += " AND a.device_id = ?"
            parameters.append(device_id)
        if since is not None:
            query += " AND a.observed_at >= ?"
            parameters.append(since.astimezone(timezone.utc).isoformat())
        query += " ORDER BY a.observed_at DESC, a.artifact_id DESC LIMIT ?"
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [
            ArtifactRecord(
                artifact_id=UUID(str(row["artifact_id"])),
                node_id=str(row["node_id"]) if row["node_id"] is not None else None,
                device_id=str(row["device_id"]) if row["device_id"] is not None else None,
                stream_key=str(row["stream_key"]) if row["stream_key"] is not None else None,
                media_type=str(row["media_type"]),
                uri=str(row["uri"]),
                checksum_sha256=(
                    str(row["checksum_sha256"]) if row["checksum_sha256"] is not None else None
                ),
                size_bytes=int(row["size_bytes"]) if row["size_bytes"] is not None else None,
                observed_at=datetime.fromisoformat(str(row["observed_at"])),
                received_at=datetime.fromisoformat(str(row["received_at"])),
                metadata=json.loads(str(row["metadata_json"])),
            )
            for row in reversed(rows)
        ]

    @staticmethod
    def _validate_limit(limit: int) -> None:
        if limit < 1:
            raise ValueError("limit must be at least one")

    @staticmethod
    def _decode_observation(row: sqlite3.Row) -> ObservationRecord:
        return ObservationRecord(
            id=UUID(str(row["id"])),
            device_id=str(row["device_id"]),
            stream_key=str(row["stream_key"]),
            observed_at=datetime.fromisoformat(str(row["observed_at"])),
            received_at=datetime.fromisoformat(str(row["received_at"])),
            value=json.loads(str(row["value_json"])),
            quality=str(row["quality"]),
            uncertainty=(
                float(row["uncertainty"]) if row["uncertainty"] is not None else None
            ),
        )

    @staticmethod
    def _is_legacy_measurement(row: sqlite3.Row) -> bool:
        # The old dashboard API projects only catalog-backed numeric observations.
        definition = SENSOR_DEFINITIONS.get(str(row["sensor_type"]))
        return definition is not None and any(
            prop.property_id == str(row["property_id"])
            for prop in definition.properties
        )

    @staticmethod
    def _decode(row: sqlite3.Row) -> StoredMeasurement:
        sensor_type = str(row["sensor_type"])
        measurement = Measurement(
            id=UUID(row["id"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            observed_at=datetime.fromisoformat(row["observed_at"]),
            sensor_id=str(row["sensor_id"]),
            property_id=str(row["property_id"]),
            value=float(row["value"]),
            unit=str(row["unit"]),
            quality=MeasurementQuality(row["quality"]),
            uncertainty=float(row["uncertainty"]) if row["uncertainty"] is not None else None,
        )
        get_property_definition(sensor_type, measurement.property_id)
        return StoredMeasurement(sensor_type, measurement)


SQLiteMeasurementReader = SQLiteRecordReader
