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
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    node_id TEXT NOT NULL REFERENCES nodes(node_id),
    device_type TEXT NOT NULL,
    device_key TEXT,
    display_name TEXT,
    location_id TEXT NOT NULL DEFAULT 'unassigned',
    UNIQUE(node_id, device_key)
);
CREATE TABLE IF NOT EXISTS streams (
    stream_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES devices(device_id),
    stream_key TEXT NOT NULL,
    value_type TEXT NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(device_id, stream_key)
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
    device_id TEXT REFERENCES devices(device_id),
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
    device_id TEXT REFERENCES devices(device_id),
    stream_id TEXT REFERENCES streams(stream_id),
    media_type TEXT NOT NULL,
    uri TEXT NOT NULL,
    checksum_sha256 TEXT,
    size_bytes INTEGER CHECK(size_bytes IS NULL OR size_bytes >= 0),
    observed_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS artifacts_device_time
    ON artifacts (device_id, observed_at DESC, artifact_id DESC);
CREATE VIEW IF NOT EXISTS sensors AS
SELECT d.device_id AS sensor_id, d.device_type AS sensor_type, n.source,
       d.node_id AS device_id, d.device_key AS device_sensor_key,
       d.display_name, d.location_id
FROM devices AS d
JOIN nodes AS n USING (node_id);
CREATE TRIGGER IF NOT EXISTS sensors_legacy_insert
INSTEAD OF INSERT ON sensors
BEGIN
    INSERT OR IGNORE INTO nodes (node_id, source)
    VALUES (COALESCE(NEW.device_id, 'local:rpi-station'), COALESCE(NEW.source, 'local'));
    INSERT OR IGNORE INTO devices
        (device_id, node_id, device_type, device_key, display_name, location_id)
    VALUES (
        NEW.sensor_id,
        COALESCE(NEW.device_id, 'local:rpi-station'),
        NEW.sensor_type,
        NEW.device_sensor_key,
        NEW.display_name,
        COALESCE(NEW.location_id, 'unassigned')
    );
END;
CREATE TRIGGER IF NOT EXISTS sensors_legacy_update
INSTEAD OF UPDATE ON sensors
BEGIN
    UPDATE devices
    SET device_type = NEW.sensor_type,
        device_key = NEW.device_sensor_key,
        display_name = NEW.display_name,
        location_id = NEW.location_id
    WHERE device_id = OLD.sensor_id;
END;
CREATE VIEW IF NOT EXISTS measurements AS
SELECT o.id, o.received_at AS created_at, o.observed_at,
       d.device_id AS sensor_id, s.stream_key AS property_id,
       o.value_number AS value, s.unit, o.quality, o.uncertainty
FROM observations AS o
JOIN streams AS s USING (stream_id)
JOIN devices AS d USING (device_id)
WHERE s.value_type = 'number';
CREATE TRIGGER IF NOT EXISTS measurements_legacy_insert
INSTEAD OF INSERT ON measurements
BEGIN
    INSERT OR IGNORE INTO streams (stream_id, device_id, stream_key, value_type, unit)
    VALUES (hex(NEW.sensor_id) || ':' || hex(NEW.property_id),
            NEW.sensor_id, NEW.property_id, 'number', NEW.unit);
    INSERT OR IGNORE INTO observations
        (id, stream_id, observed_at, received_at, value_json, value_number, quality, uncertainty)
    VALUES (NEW.id, hex(NEW.sensor_id) || ':' || hex(NEW.property_id),
            NEW.observed_at, NEW.created_at, CAST(NEW.value AS TEXT), NEW.value,
            NEW.quality, NEW.uncertainty);
END;
