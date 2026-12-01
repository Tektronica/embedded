-- The only contract between acquisition (sole writer) and its readers (web, notifications).
-- Bump SCHEMA_VERSION in weather_station/shared/db/__init__.py with any change here.
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    source TEXT NOT NULL CHECK(source IN ('local', 'remote')),
    credential_hash TEXT UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    last_seen_at TEXT
);
INSERT OR IGNORE INTO devices (device_id, source) VALUES ('local:rpi-station', 'local');
CREATE TABLE IF NOT EXISTS sensors (
    sensor_id TEXT PRIMARY KEY,
    sensor_type TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'local' CHECK(source IN ('local', 'remote')),
    device_id TEXT NOT NULL DEFAULT 'local:rpi-station' REFERENCES devices(device_id),
    device_sensor_key TEXT,
    display_name TEXT,
    location_id TEXT NOT NULL DEFAULT 'unassigned',
    UNIQUE(device_id, device_sensor_key)
);
CREATE TABLE IF NOT EXISTS measurements (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    sensor_id TEXT NOT NULL REFERENCES sensors(sensor_id),
    property_id TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL,
    quality TEXT NOT NULL,
    uncertainty REAL
);
CREATE INDEX IF NOT EXISTS measurements_sensor_property_time
    ON measurements (sensor_id, property_id, observed_at DESC);
