import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from data_acquisition.shared.db import SCHEMA_VERSION
from data_acquisition.shared.errors import (
    DatabaseUnavailable,
    RecordPersistenceError,
    SchemaVersionMismatch,
)
from data_acquisition.shared.records import (
    ArtifactRecord,
    EventRecord,
    InstrumentInfo,
    NodeInfo,
    ObservationAggregate,
    ObservationRecord,
    StreamDefinition,
)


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
            raise RecordPersistenceError("SQLite record read failed") from error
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

    def streams(self, instrument_id: str | None = None) -> list[StreamDefinition]:
        with self._connection() as connection:
            if instrument_id is None:
                rows = connection.execute(
                    """
                    SELECT instrument_id, stream_key, value_type, unit, metadata_json
                    FROM streams
                    ORDER BY instrument_id, stream_key
                    """
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT instrument_id, stream_key, value_type, unit, metadata_json
                    FROM streams WHERE instrument_id = ?
                    ORDER BY stream_key
                    """,
                    (instrument_id,),
                ).fetchall()
        return [
            StreamDefinition.model_validate(
                {
                    "instrument_id": row["instrument_id"],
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
                       COUNT(i.instrument_id) AS instrument_count
                FROM nodes AS n
                LEFT JOIN instruments AS i USING (node_id)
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
                    "instrument_count": int(row["instrument_count"]),
                }
            )
            for row in rows
        ]

    def instruments(self) -> list[InstrumentInfo]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT i.instrument_id, i.node_id, n.source, i.instrument_type, i.instrument_key,
                       i.display_name, i.location_id, n.enabled, n.last_contact_at,
                       MAX(o.observed_at) AS last_observed_at,
                       COUNT(DISTINCT s.stream_id) AS stream_count
                FROM instruments AS i
                JOIN nodes AS n USING (node_id)
                LEFT JOIN streams AS s USING (instrument_id)
                LEFT JOIN observations AS o USING (stream_id)
                GROUP BY i.instrument_id
                ORDER BY COALESCE(i.display_name, i.instrument_id), i.instrument_id
                """
            ).fetchall()
        return [
            InstrumentInfo.model_validate(
                {
                    "instrument_id": row["instrument_id"],
                    "node_id": row["node_id"],
                    "source": row["source"],
                    "instrument_type": row["instrument_type"],
                    "instrument_key": row["instrument_key"],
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
            SELECT o.id, s.instrument_id, s.stream_key, o.observed_at, o.received_at,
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

    def latest_observation_before(self, cutoff: datetime) -> ObservationRecord | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT o.id, s.instrument_id, s.stream_key, o.observed_at, o.received_at,
                       o.value_json, o.quality, o.uncertainty
                FROM observations AS o
                JOIN streams AS s USING (stream_id)
                WHERE o.observed_at < ?
                ORDER BY o.observed_at DESC, o.id DESC
                LIMIT 1
                """,
                (cutoff.astimezone(timezone.utc).isoformat(),),
            ).fetchone()
        return self._decode_observation(row) if row is not None else None

    def observations(
        self,
        instrument_id: str,
        stream_key: str,
        since: datetime | None = None,
        limit: int = 3000,
    ) -> list[ObservationRecord]:
        self._validate_limit(limit)
        query = """
            SELECT o.id, s.instrument_id, s.stream_key, o.observed_at, o.received_at,
                   o.value_json, o.quality, o.uncertainty
            FROM observations AS o
            JOIN streams AS s USING (stream_id)
            WHERE s.instrument_id = ? AND s.stream_key = ?
        """
        parameters: list[object] = [instrument_id, stream_key]
        if since is not None:
            query += " AND o.observed_at >= ?"
            parameters.append(since.astimezone(timezone.utc).isoformat())
        query += " ORDER BY o.observed_at DESC, o.id DESC LIMIT ?"
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._decode_observation(row) for row in reversed(rows)]

    def aggregate_observations(
        self,
        instrument_id: str,
        stream_key: str,
        since: datetime,
        until: datetime,
        bucket_seconds: int,
        limit: int = 1000,
    ) -> list[ObservationAggregate]:
        self._validate_limit(limit)
        if bucket_seconds < 1:
            raise ValueError("bucket_seconds must be at least one")
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT
                    CAST(
                        (
                            CAST(strftime('%s', o.observed_at) AS INTEGER)
                            - CAST(strftime('%s', ?) AS INTEGER)
                        ) / ? AS INTEGER
                    ) AS bucket,
                    AVG(o.value_number) AS average_value,
                    COUNT(*) AS sample_count
                FROM observations AS o
                JOIN streams AS s USING (stream_id)
                WHERE s.instrument_id = ?
                  AND s.stream_key = ?
                  AND o.observed_at >= ?
                  AND o.observed_at <= ?
                  AND o.value_number IS NOT NULL
                GROUP BY bucket
                ORDER BY bucket
                LIMIT ?
                """,
                (
                    since.astimezone(timezone.utc).isoformat(),
                    bucket_seconds,
                    instrument_id,
                    stream_key,
                    since.astimezone(timezone.utc).isoformat(),
                    until.astimezone(timezone.utc).isoformat(),
                    limit,
                ),
            ).fetchall()
        return [
            ObservationAggregate(
                observed_at=since.astimezone(timezone.utc)
                + timedelta(seconds=int(row["bucket"]) * bucket_seconds),
                value=float(row["average_value"]),
                count=int(row["sample_count"]),
            )
            for row in rows
        ]

    def events(
        self,
        since: datetime | None = None,
        event_type: str | None = None,
        limit: int = 3000,
    ) -> list[EventRecord]:
        self._validate_limit(limit)
        query = """
            SELECT event_id, node_id, instrument_id, event_type, occurred_at, received_at,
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
                instrument_id=str(row["instrument_id"]) if row["instrument_id"] is not None else None,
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
        instrument_id: str | None = None,
        since: datetime | None = None,
        limit: int = 3000,
    ) -> list[ArtifactRecord]:
        self._validate_limit(limit)
        query = """
            SELECT a.artifact_id, a.node_id, a.instrument_id, s.stream_key,
                   a.media_type, a.uri, a.checksum_sha256, a.size_bytes,
                   a.observed_at, a.received_at, a.metadata_json
            FROM artifacts AS a
            LEFT JOIN streams AS s USING (stream_id)
            WHERE 1 = 1
        """
        parameters: list[object] = []
        if instrument_id is not None:
            query += " AND a.instrument_id = ?"
            parameters.append(instrument_id)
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
                instrument_id=str(row["instrument_id"]) if row["instrument_id"] is not None else None,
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
            instrument_id=str(row["instrument_id"]),
            stream_key=str(row["stream_key"]),
            observed_at=datetime.fromisoformat(str(row["observed_at"])),
            received_at=datetime.fromisoformat(str(row["received_at"])),
            value=json.loads(str(row["value_json"])),
            quality=str(row["quality"]),
            uncertainty=(
                float(row["uncertainty"]) if row["uncertainty"] is not None else None
            ),
        )
