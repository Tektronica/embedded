import json
import re
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from flask import Flask

from data_acquisition.shared.db import SCHEMA_VERSION, schema_sql
from data_acquisition.shared.errors import InvalidStatusConfiguration
from data_acquisition.shared.registry import TEMPERATURE
from data_acquisition.web.app import create_app


def create_database(path: Path) -> sqlite3.Connection:
    """Builds the database the way acquisition would, without importing the writer."""
    connection = sqlite3.connect(path)
    connection.executescript(schema_sql())
    connection.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
    connection.commit()
    return connection


def insert_reading(
    connection: sqlite3.Connection,
    value: float,
    age: timedelta = timedelta(0),
) -> None:
    connection.execute(
        "INSERT OR IGNORE INTO sensors (sensor_id, sensor_type) VALUES ('sensor-am2302', 'temperature_humidity')"
    )
    observed_at = (datetime.now(timezone.utc) - age).isoformat()
    connection.execute(
        """
        INSERT INTO measurements
            (id, created_at, observed_at, sensor_id, property_id, value, unit, quality, uncertainty)
        VALUES ('8a1f3e2c-0000-4000-8000-000000000001', ?, ?,
                'sensor-am2302', ?, ?, ?, 'valid', NULL)
        """,
        (observed_at, observed_at, TEMPERATURE.property_id, value, TEMPERATURE.si_unit),
    )
    connection.commit()


class WebApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "weather.sqlite3"
        self.config_path = Path(self.temporary_directory.name) / "config.json"
        self.config_path.write_text(
            json.dumps({"storage": {"database_path": str(self.database_path)}})
        )
        app = create_app(
            {
                "TESTING": True,
                "WEB_ADMIN_USERNAME": "test-admin",
                "WEB_ADMIN_PASSWORD": "test-password",
                "SECRET_KEY": "test-session-secret-key-that-is-long-enough",
            },
            self.config_path,
        )
        self.client = app.test_client()
        self._login(self.client)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    @staticmethod
    def _login(client: Any) -> None:
        response = client.get("/login")
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        if match is None:
            raise AssertionError("Login form did not contain a CSRF token")
        login = client.post(
            "/login",
            data={
                "username": "test-admin",
                "password": "test-password",
                "csrf_token": match.group(1).decode("ascii"),
            },
        )
        if login.status_code != 303:
            raise AssertionError("Test operator login failed")

    def test_stored_reading_renders_in_display_units(self) -> None:
        connection = create_database(self.database_path)
        insert_reading(connection, 294.65)
        connection.close()

        readings = self.client.get("/api/readings")
        series = self.client.get("/api/series/sensor-am2302?property=air-temperature")
        dashboard = self.client.get("/streams")
        overview = self.client.get("/")

        self.assertEqual(readings.status_code, 200)
        self.assertEqual(readings.json[0]["measurement"]["value"], 294.65)
        self.assertEqual(series.json["measurements"][0]["value"], 294.65)
        self.assertIn(b"Temperature and humidity", dashboard.data)
        self.assertIn(b"21.5", dashboard.data)
        self.assertIn('aria-label="Temperature in °C'.encode(), dashboard.data)
        self.assertIn(b'aria-label="Primary navigation"', overview.data)
        self.assertIn(b'href="/operations"', overview.data)
        self.assertIn(b">Overview</a>", overview.data)
        self.assertIn(b">Streams</a>", overview.data)

    def test_sensor_without_recent_readings_is_marked_stale(self) -> None:
        connection = create_database(self.database_path)
        insert_reading(connection, 294.65, timedelta(minutes=6))
        connection.close()

        dashboard = self.client.get("/streams")

        self.assertIn(b"1 of 1 stale", dashboard.data)
        self.assertIn(b"(stale)", dashboard.data)

    def test_empty_dashboard_renders(self) -> None:
        create_database(self.database_path).close()

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Overview", response.data)
        self.assertIn(b"No devices are registered", response.data)

    def test_generic_device_observations_do_not_break_legacy_dashboard(self) -> None:
        connection = create_database(self.database_path)
        connection.execute(
            "INSERT INTO nodes (node_id, source) VALUES ('camera-node', 'remote')"
        )
        connection.execute(
            """
            INSERT INTO devices (device_id, node_id, device_type)
            VALUES ('camera-01', 'camera-node', 'camera')
            """
        )
        stream_id = f"{'camera-01'.encode().hex().upper()}:{'frame-rate'.encode().hex().upper()}"
        connection.execute(
            """
            INSERT INTO streams (stream_id, device_id, stream_key, value_type, unit)
            VALUES (?, 'camera-01', 'frame-rate', 'number', 'fps')
            """,
            (stream_id,),
        )
        connection.execute(
            """
            INSERT INTO observations
                (id, stream_id, observed_at, received_at, value_json, value_number, quality)
            VALUES (?, ?, '2026-12-01T12:00:00+00:00',
                    '2026-12-01T12:00:01+00:00', '30', 30, 'valid')
            """,
            (str(uuid4()), stream_id),
        )
        connection.execute(
            """
            INSERT INTO events
                (event_id, node_id, device_id, event_type, occurred_at, received_at,
                 schema_version, payload_json)
            VALUES (?, 'camera-node', 'camera-01', 'capture.completed',
                    '2026-12-01T12:00:00+00:00', '2026-12-01T12:00:01+00:00', 1,
                    '{"frames":1}')
            """,
            (str(uuid4()),),
        )
        connection.execute(
            """
            INSERT INTO artifacts
                (artifact_id, node_id, device_id, media_type, uri, observed_at,
                 received_at, metadata_json)
            VALUES (?, 'camera-node', 'camera-01', 'image/jpeg',
                    'file:///captures/frame.jpg', '2026-12-01T12:00:00+00:00',
                    '2026-12-01T12:00:01+00:00', '{}')
            """,
            (str(uuid4()),),
        )
        connection.execute(
            "UPDATE nodes SET last_contact_at = ? WHERE node_id = 'camera-node'",
            ("2026-12-01T12:00:01+00:00",),
        )
        connection.commit()
        connection.close()

        self.assertEqual(self.client.get("/").status_code, 200)
        overview = self.client.get("/").data
        self.assertIn(b"camera-01", overview)
        self.assertIn(b"Recent observations", overview)
        self.assertIn(b">30 <", overview)
        self.assertIn(b">fps</span>", overview)
        self.assertIn(b"Last contact Dec 01", overview)
        self.assertIn(b"capture.completed", overview)
        self.assertIn(b"image/jpeg", overview)
        self.assertIn(b"file:///captures/frame.jpg", overview)
        self.assertEqual(self.client.get("/streams").status_code, 200)
        self.assertEqual(self.client.get("/operations").status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 404)

    def test_missing_database_returns_service_unavailable(self) -> None:
        response = self.client.get("/api/readings")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["error"]["code"], "database_unavailable")

    def test_unsupported_schema_version_returns_service_unavailable(self) -> None:
        connection = create_database(self.database_path)
        connection.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION + 1,))
        connection.commit()
        connection.close()

        response = self.client.get("/api/readings")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["error"]["code"], "schema_version_mismatch")

    def test_web_exposes_no_measurement_write_endpoints(self) -> None:
        create_database(self.database_path).close()

        self.assertEqual(self.client.post("/api/readings", json={}).status_code, 405)
        self.assertEqual(self.client.post("/api/sensors", json={}).status_code, 404)
        self.assertEqual(self.client.post("/operations").status_code, 405)
        self.assertEqual(self.client.get("/operations").status_code, 200)

    def test_dashboard_and_api_require_operator_login(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "WEB_ADMIN_USERNAME": "test-admin",
                "WEB_ADMIN_PASSWORD": "test-password",
                "SECRET_KEY": "test-session-secret-key-that-is-long-enough",
            },
            self.config_path,
        )
        client = app.test_client()

        self.assertEqual(client.get("/").status_code, 302)
        self.assertEqual(client.get("/api/readings").status_code, 401)

    def test_dashboard_is_unavailable_without_credentials(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "WEB_ADMIN_USERNAME": None,
                "WEB_ADMIN_PASSWORD": None,
                "SECRET_KEY": None,
            },
            self.config_path,
        )

        self.assertEqual(app.test_client().get("/").status_code, 503)

    def test_health_page_shows_sensor_location_device_and_systemd_status(self) -> None:
        connection = create_database(self.database_path)
        connection.execute(
            "INSERT INTO nodes (node_id, source, enabled, last_contact_at) "
            "VALUES ('node-01', 'remote', 1, '2026-10-20T07:00:00+00:00')"
        )
        connection.execute(
            """
            INSERT INTO sensors
                (sensor_id, sensor_type, source, device_id, device_sensor_key, location_id)
            VALUES ('sensor-remote', 'temperature_humidity', 'remote', 'node-01', 'th-01', 'greenhouse')
            """
        )
        connection.execute(
            "INSERT INTO sensors (sensor_id, sensor_type) "
            "VALUES ('sensor-local-no-data', 'temperature_humidity')"
        )
        connection.execute(
            "INSERT INTO nodes (node_id, source, enabled) VALUES ('node-disabled', 'remote', 0)"
        )
        connection.execute(
            """
            INSERT INTO sensors
                (sensor_id, sensor_type, source, device_id, device_sensor_key, location_id)
            VALUES ('sensor-disabled', 'temperature_humidity', 'remote', 'node-disabled', 'th-02', 'shed')
            """
        )
        current = datetime.now(timezone.utc)
        reporting_at = current.isoformat()
        stale_at = (current - timedelta(minutes=6)).isoformat()
        for sensor_id, observed_at in (
            ("sensor-reporting", reporting_at),
            ("sensor-stale", stale_at),
        ):
            connection.execute(
                "INSERT INTO sensors (sensor_id, sensor_type) VALUES (?, 'temperature_humidity')",
                (sensor_id,),
            )
            connection.execute(
                """
                INSERT INTO measurements
                    (id, created_at, observed_at, sensor_id, property_id, value, unit, quality, uncertainty)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'valid', NULL)
                """,
                (
                    str(uuid4()),
                    observed_at,
                    observed_at,
                    sensor_id,
                    TEMPERATURE.property_id,
                    294.65,
                    TEMPERATURE.si_unit,
                ),
            )
        connection.commit()
        connection.close()

        response = self.client.get("/operations")
        dashboard = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'aria-label="Primary navigation"', response.data)
        self.assertIn(b'href="/"', response.data)
        self.assertIn(b'aria-current="page"', response.data)
        self.assertIn(b">Overview</a>", response.data)
        self.assertIn(b">Streams</a>", response.data)
        self.assertIn(b"<h1 class=\"text-lg font-semibold\">Operations</h1>", response.data)
        self.assertIn(b'aria-label="Device health"', response.data)
        self.assertIn(b"space-y-3 md:hidden", response.data)
        self.assertIn(b"hidden overflow-x-auto md:block", response.data)
        self.assertIn(b"greenhouse", response.data)
        self.assertIn(b"node-01", response.data)
        self.assertIn(b"sensor-local-no-data", response.data)
        self.assertIn(b"Reporting", response.data)
        self.assertIn(b"No observations", response.data)
        self.assertIn(b"Stale", response.data)
        self.assertIn(b"Disabled", response.data)
        self.assertIn(b"Services and timers", response.data)
        self.assertIn(b"data-acquisition.service", response.data)
        self.assertNotIn(b"weather-acquisition.service", response.data)
        self.assertIn(b"greenhouse", dashboard.data)
        self.assertIn(b"node-01", dashboard.data)

    def test_unknown_sensor_series_returns_not_found(self) -> None:
        create_database(self.database_path).close()

        response = self.client.get("/api/series/not-registered?property=air-temperature")

        self.assertEqual(response.status_code, 404)


class StatusConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "config.json"

    def tearDown(self) -> None:
        self.directory.cleanup()

    def _create(self, document: Any) -> Flask:
        self.path.write_text(json.dumps(document))
        return create_app(
            {
                "TESTING": True,
                "WEB_ADMIN_USERNAME": None,
                "WEB_ADMIN_PASSWORD": None,
                "SECRET_KEY": None,
            },
            self.path,
        )

    def test_stale_after_defaults_to_five_minutes(self) -> None:
        app = self._create({})

        self.assertEqual(app.config["STALE_AFTER"], timedelta(minutes=5))

    def test_stale_after_reads_the_status_section(self) -> None:
        app = self._create({"status": {"stale_after_minutes": 12}})

        self.assertEqual(app.config["STALE_AFTER"], timedelta(minutes=12))

    def test_database_path_reads_the_storage_section(self) -> None:
        app = self._create({"storage": {"database_path": "data/weather.sqlite3"}})

        self.assertEqual(app.config["DATABASE_PATH"], Path("data/weather.sqlite3"))

    def test_stale_after_rejects_wrong_type_and_bool(self) -> None:
        for value in ("5", 2.5, True):
            with self.subTest(value=value):
                with self.assertRaisesRegex(InvalidStatusConfiguration, "integer"):
                    self._create({"status": {"stale_after_minutes": value}})

    def test_stale_after_must_be_positive(self) -> None:
        with self.assertRaisesRegex(InvalidStatusConfiguration, "positive"):
            self._create({"status": {"stale_after_minutes": 0}})

    def test_unknown_status_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidStatusConfiguration, "stale_after_minute"):
            self._create({"status": {"stale_after_minute": 5}})

    def test_status_section_must_be_an_object(self) -> None:
        with self.assertRaisesRegex(InvalidStatusConfiguration, "must be an object"):
            self._create({"status": 5})


class MetadataEditingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.database_path = Path(self.directory.name) / "platform.sqlite3"
        config_path = Path(self.directory.name) / "config.json"
        config_path.write_text(json.dumps({"storage": {"database_path": str(self.database_path)}}))
        app = create_app(
            {
                "TESTING": True,
                "WEB_ADMIN_USERNAME": "admin",
                "WEB_ADMIN_PASSWORD": "admin",
                "SECRET_KEY": "test-session-secret-key-that-is-long-enough",
            },
            config_path,
        )
        self.client = app.test_client()
        connection = create_database(self.database_path)
        connection.execute(
            "INSERT INTO nodes (node_id, source) VALUES ('node-01', 'remote')"
        )
        connection.execute(
            """
            INSERT INTO devices (device_id, node_id, device_type, location_id)
            VALUES ('device-01', 'node-01', 'camera', 'unassigned')
            """
        )
        connection.execute(
            """
            INSERT INTO devices
                (device_id, node_id, device_type, display_name, location_id)
            VALUES ('device-02', 'node-01', 'camera', 'Camera', 'back-room')
            """
        )
        connection.commit()
        connection.close()

    def tearDown(self) -> None:
        self.directory.cleanup()

    @staticmethod
    def _csrf(response: Any) -> str:
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        if match is None:
            raise AssertionError("Login form did not contain a CSRF token")
        return match.group(1).decode("ascii")

    def test_metadata_edits_require_authentication_and_csrf(self) -> None:
        response = self.client.post(
            "/configuration/devices/device-01",
            data={"display_name": "Camera", "location_id": "entry"},
        )
        self.assertEqual(response.status_code, 401)

        login_page = self.client.get("/login")
        csrf = self._csrf(login_page)
        self.assertEqual(
            self.client.post(
                "/login",
                data={
                    "username": "admin",
                    "password": "incorrect-password",
                    "csrf_token": csrf,
                },
            ).status_code,
            401,
        )
        login = self.client.post(
            "/login",
            data={"username": "admin", "password": "admin", "csrf_token": csrf},
        )
        self.assertEqual(login.status_code, 303)

        self.assertEqual(
            self.client.post(
                "/configuration/devices/device-01",
                data={"display_name": "Camera", "location_id": "entry"},
            ).status_code,
            400,
        )
        overview = self.client.get("/")
        csrf = self._csrf(overview)
        node_update = self.client.post(
            "/configuration/nodes/node-01",
            data={
                "display_name": "Acquisition node",
                "location_id": "utility-room",
                "csrf_token": csrf,
            },
        )
        self.assertEqual(node_update.status_code, 303)
        updated = self.client.post(
            "/configuration/devices/device-01",
            data={
                "display_name": "Camera",
                "location_id": "entry",
                "csrf_token": csrf,
            },
        )
        self.assertEqual(updated.status_code, 303)
        overview_data = self.client.get("/").data
        self.assertIn(b"Camera", overview_data)
        self.assertIn(b"device-01", overview_data)
        self.assertIn(b"device-02", overview_data)
        self.assertIn(b"Acquisition node", overview_data)
        self.assertIn(b"utility-room", overview_data)
        connection = sqlite3.connect(self.database_path)
        try:
            node = connection.execute(
                "SELECT display_name, location_id FROM nodes WHERE node_id = 'node-01'"
            ).fetchone()
            device = connection.execute(
                "SELECT display_name, location_id FROM devices WHERE device_id = 'device-01'"
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(node, ("Acquisition node", "utility-room"))
        self.assertEqual(device, ("Camera", "entry"))

    def test_blank_metadata_resets_to_system_identity_and_unassigned(self) -> None:
        login_page = self.client.get("/login")
        self.client.post(
            "/login",
            data={
                "username": "admin",
                "password": "admin",
                "csrf_token": self._csrf(login_page),
            },
        )
        csrf = self._csrf(self.client.get("/"))
        response = self.client.post(
            "/configuration/nodes/node-01",
            data={"display_name": " ", "location_id": "", "csrf_token": csrf},
        )

        self.assertEqual(response.status_code, 303)
        connection = sqlite3.connect(self.database_path)
        try:
            node = connection.execute(
                "SELECT display_name, location_id FROM nodes WHERE node_id = 'node-01'"
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(node, (None, "unassigned"))
        overview = self.client.get("/").data
        self.assertIn(b"node-01", overview)
        self.assertIn(b"unassigned", overview)


if __name__ == "__main__":
    unittest.main()
