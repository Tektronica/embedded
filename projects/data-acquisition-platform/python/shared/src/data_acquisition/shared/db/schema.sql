CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS nodes (
    node_id TEXT PRIMARY KEY,
    source TEXT NOT NULL CHECK(source IN ('local', 'remote')),
    credential_hash TEXT UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    last_contact_at TEXT,
    display_name TEXT,
    location_id TEXT NOT NULL DEFAULT 'unassigned'
);
INSERT OR IGNORE INTO nodes (node_id, source) VALUES ('local:rpi-station', 'local');
CREATE TABLE IF NOT EXISTS instruments (
    instrument_id TEXT PRIMARY KEY,
    node_id TEXT NOT NULL REFERENCES nodes(node_id),
    instrument_type TEXT NOT NULL,
    instrument_key TEXT,
    display_name TEXT,
    location_id TEXT NOT NULL DEFAULT 'unassigned',
    UNIQUE(node_id, instrument_key)
);
CREATE TABLE IF NOT EXISTS streams (
    stream_id TEXT PRIMARY KEY,
    instrument_id TEXT NOT NULL REFERENCES instruments(instrument_id),
    stream_key TEXT NOT NULL,
    value_type TEXT NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(instrument_id, stream_key)
);
CREATE TABLE IF NOT EXISTS observations (
    id TEXT PRIMARY KEY,
    stream_id TEXT NOT NULL REFERENCES streams(stream_id),
    observed_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    value_json TEXT NOT NULL,
    value_number REAL,
    quality TEXT NOT NULL,
    uncertainty REAL
);
CREATE INDEX IF NOT EXISTS observations_stream_time
    ON observations (stream_id, observed_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    node_id TEXT REFERENCES nodes(node_id),
    instrument_id TEXT REFERENCES instruments(instrument_id),
    event_type TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    schema_version INTEGER NOT NULL CHECK(schema_version > 0),
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_type_time
    ON events (event_type, occurred_at DESC, event_id DESC);
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    node_id TEXT REFERENCES nodes(node_id),
    instrument_id TEXT REFERENCES instruments(instrument_id),
    stream_id TEXT REFERENCES streams(stream_id),
    media_type TEXT NOT NULL,
    uri TEXT NOT NULL,
    checksum_sha256 TEXT,
    size_bytes INTEGER CHECK(size_bytes IS NULL OR size_bytes >= 0),
    observed_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS artifacts_instrument_time
    ON artifacts (instrument_id, observed_at DESC, artifact_id DESC);
