import json
import re
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from flask import Flask
from flask.testing import FlaskClient

from data_acquisition.shared.db import SCHEMA_VERSION
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter
from data_acquisition.shared.errors import InvalidStatusConfiguration
from data_acquisition.shared.records import (
    ArtifactRecord,
    EventRecord,
    ObservationRecord,
    StreamDefinition,
)
from data_acquisition.web.app import create_app
from data_acquisition.web.systemd_status import UnitStatus

STREAM = StreamDefinition(
    instrument_id="camera-01",
    stream_key="frame-rate",
    value_type="number",
    unit="fps",
    metadata={"label": "Frame rate", "display_unit": "fps"},
)


class FakeSystemdStatusReader:
    def statuses(self) -> tuple[UnitStatus, ...]:
        return (UnitStatus("data-acquisition.service", "active"),)


class WebTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.database_path = Path(self.directory.name) / "platform.sqlite3"
        self.config_path = Path(self.directory.name) / "config.json"
        self._write_config({"storage": {"database_path": str(self.database_path)}})

    def tearDown(self) -> None:
        self.directory.cleanup()

    def _write_config(self, document: dict[str, object]) -> None:
        self.config_path.write_text(json.dumps(document))

    def _create_app(self, **overrides: Any) -> Flask:
        config: dict[str, Any] = {
            "TESTING": True,
            "WEB_ADMIN_USERNAME": "test-admin",
            "WEB_ADMIN_PASSWORD": "test-password",
            "SECRET_KEY": "test-session-secret-key-that-is-long-enough",
        }
        config.update(overrides)
        return create_app(
            config,
            self.config_path,
            systemd_status_reader=FakeSystemdStatusReader(),
        )

    def _client(self) -> FlaskClient:
        client = self._create_app().test_client()
        login_page = client.get("/login")
        csrf = self._csrf(login_page)
        login = client.post(
            "/login",
            data={
                "username": "test-admin",
                "password": "test-password",
                "csrf_token": csrf,
            },
        )
        self.assertEqual(login.status_code, 303)
        return client

    @staticmethod
    def _csrf(response: Any) -> str:
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        if match is None:
            raise AssertionError("Page did not contain a CSRF token")
        return match.group(1).decode("ascii")

    def _writer(self) -> SQLiteRecordWriter:
        writer = SQLiteRecordWriter(self.database_path)
        writer.register_node("camera-node", "remote")
        writer.register_instrument(
            "camera-01",
            "camera-node",
            "camera",
            display_name="Entry camera",
            location_id="front-door",
        )
        writer.register_stream(STREAM)
        return writer


class OverviewTests(WebTestCase):
    def test_instrument_cards_show_latest_reading_for_each_stream(self) -> None:
        writer = self._writer()
        writer.register_stream(
            StreamDefinition(
                instrument_id="camera-01",
                stream_key="temperature",
                value_type="number",
                unit="K",
                metadata={
                    "label": "Air temperature",
                    "display_unit": "°C",
                    "display_offset": -273.15,
                    "quantity_kind_uri": "http://qudt.org/vocab/quantitykind/Temperature",
                },
            )
        )
        now = datetime.now(timezone.utc)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id="camera-01",
                    stream_key="frame-rate",
                    observed_at=now - timedelta(minutes=1),
                    value=24,
                ),
                ObservationRecord(
                    instrument_id="camera-01",
                    stream_key="frame-rate",
                    observed_at=now,
                    value=30,
                ),
                ObservationRecord(
                    instrument_id="camera-01",
                    stream_key="temperature",
                    observed_at=now,
                    value=293.15,
                ),
            ]
        )

        response = self._client().get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Frame rate", response.data)
        self.assertIn(b"30.0 fps", response.data)
        self.assertNotIn(b"24.0 fps", response.data)
        self.assertIn(b"Air temperature", response.data)
        self.assertIn("20.0 °C".encode(), response.data)

    def test_instrument_card_marks_streams_without_readings(self) -> None:
        self._writer()

        response = self._client().get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"frame-rate", response.data)
        self.assertIn(b"No reading yet", response.data)

    def test_overview_renders_generic_nodes_instruments_streams_and_records(self) -> None:
        writer = self._writer()
        observed_at = datetime.now(timezone.utc)
        writer.save_observation(
            ObservationRecord(
                instrument_id="camera-01",
                stream_key="frame-rate",
                observed_at=observed_at,
                value=30,
            )
        )
        writer.save_event(
            EventRecord(
                event_type="capture.completed",
                occurred_at=observed_at,
                instrument_id="camera-01",
                payload={"frames": 1},
            )
        )
        writer.save_artifact(
            ArtifactRecord(
                media_type="image/jpeg",
                uri="file:///captures/frame.jpg",
                observed_at=observed_at,
                instrument_id="camera-01",
                stream_key="frame-rate",
            )
        )

        client = self._client()
        response = client.get("/")

        self.assertEqual(response.status_code, 200)
        for expected in (
            b"Nodes",
            b"Instruments",
            b"Streams",
            b"Trends",
            b"Observation trends",
            b"camera-node",
            b"Entry camera",
            b"camera-01",
            b"frame-rate",
            b"capture.completed",
            b"image/jpeg",
            b"file:///captures/frame.jpg",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, response.data)
        self.assertNotIn(b">Streams</a>", response.data)
        self.assertNotIn(b"Recent observations", response.data)
        self.assertLess(
            response.data.index(b"<h2 class=\"text-lg font-semibold\">Trends</h2>"),
            response.data.index(b"<h2 class=\"text-lg font-semibold\">Nodes</h2>"),
        )
        self.assertIn(b"<details", response.data)
        self.assertIn(b"Online", response.data)
        self.assertNotIn(b"Enabled", response.data)
        self.assertNotIn(b"Reporting", response.data)
        self.assertEqual(client.get("/streams").status_code, 404)

    def test_trends_compare_matching_units(self) -> None:
        writer = self._writer()
        writer.register_node("second-node", "remote")
        writer.register_instrument("camera-02", "second-node", "camera")
        writer.register_stream(
            StreamDefinition(
                instrument_id="camera-02",
                stream_key="frame-rate",
                value_type="number",
                unit="fps",
                metadata={"label": "Frame rate"},
            )
        )
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id=instrument_id,
                    stream_key="frame-rate",
                    observed_at=now - timedelta(hours=hour),
                    value=value,
                )
                for hour in range(61)
                for instrument_id, value in (("camera-01", 30), ("camera-02", 40))
            ]
        )
        client = self._client()
        selection = {
            "series": '["camera-01","frame-rate"]',
            "compare": '["camera-02","frame-rate"]',
        }

        chart = client.get("/", query_string=selection)
        self.assertEqual(chart.status_code, 200)
        self.assertIn(b"Latest aligned delta (compare", chart.data)
        self.assertIn(b": 10 fps", chart.data)

    def test_trend_comparison_rejects_a_different_unit(self) -> None:
        writer = self._writer()
        writer.register_stream(
            StreamDefinition(
                instrument_id="camera-01",
                stream_key="temperature",
                value_type="number",
                unit="Cel",
            )
        )

        response = self._client().get(
            "/",
            query_string={
                "series": '["camera-01","frame-rate"]',
                "compare": '["camera-01","temperature"]',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Choose a trend with the same unit to compare.", response.data)
        self.assertNotIn(b"Latest aligned delta", response.data)

    def test_trend_values_use_stream_display_unit_conversion(self) -> None:
        writer = self._writer()
        writer.register_stream(
            StreamDefinition(
                instrument_id="camera-01",
                stream_key="temperature",
                value_type="number",
                unit="K",
                metadata={
                    "display_unit": "°C",
                    "display_scale": 1,
                    "display_offset": -273.15,
                },
            )
        )
        writer.save_observation(
            ObservationRecord(
                instrument_id="camera-01",
                stream_key="temperature",
                observed_at=datetime.now(timezone.utc),
                value=293.15,
            )
        )

        response = self._client().get(
            "/",
            query_string={
                "series": '["camera-01","temperature"]',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("temperature · Entry camera".encode(), response.data)
        self.assertIn("· Remote · camera-node · °C".encode(), response.data)
        self.assertIn(b">20.0<", response.data)

    def test_temperature_unit_toggle_converts_chart_and_persists_via_cookie(self) -> None:
        writer = self._writer()
        writer.register_stream(
            StreamDefinition(
                instrument_id="camera-01",
                stream_key="temperature",
                value_type="number",
                unit="K",
                metadata={
                    "display_unit": "°C",
                    "display_scale": 1,
                    "display_offset": -273.15,
                    "quantity_kind_uri": "http://qudt.org/vocab/quantitykind/Temperature",
                },
            )
        )
        writer.save_observation(
            ObservationRecord(
                instrument_id="camera-01",
                stream_key="temperature",
                observed_at=datetime.now(timezone.utc),
                value=293.15,
            )
        )
        client = self._client()
        selection = {"series": '["camera-01","temperature"]'}

        celsius = client.get("/", query_string=selection)
        self.assertIn("· °C".encode(), celsius.data)
        self.assertIn("20.0 °C".encode(), celsius.data)

        toggle = client.get("/temperature-unit/f", query_string=selection)
        self.assertEqual(toggle.status_code, 303)
        self.assertIn("series=", toggle.headers["Location"])
        self.assertIn(
            "temperature_unit=f",
            toggle.headers["Set-Cookie"],
        )

        fahrenheit = client.get(toggle.headers["Location"])
        self.assertEqual(fahrenheit.status_code, 200)
        self.assertIn("· °F".encode(), fahrenheit.data)
        self.assertIn("68.0 °F".encode(), fahrenheit.data)
        self.assertNotIn("20.0 °C".encode(), fahrenheit.data)
        self.assertIn(b">68<", fahrenheit.data)
        self.assertNotIn("· °C".encode(), fahrenheit.data)

    def test_temperature_unit_rejects_unknown_code(self) -> None:
        response = self._client().get("/temperature-unit/kelvin")
        self.assertEqual(response.status_code, 400)

    def test_default_trend_range_preserves_minute_samples(self) -> None:
        writer = self._writer()
        observed_at = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id="camera-01",
                    stream_key="frame-rate",
                    observed_at=observed_at - timedelta(minutes=5 - minute),
                    value=minute + 1,
                )
                for minute in (0, 1)
            ]
        )

        response = self._client().get(
            "/",
            query_string={
                "series": '["camera-01","frame-rate"]',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'value="24h" selected', response.data)
        self.assertIn(b"2 readings in 2 buckets", response.data)

    def test_chart_x_axis_fits_one_selected_series(self) -> None:
        writer = self._writer()
        observed_at = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id="camera-01",
                    stream_key="frame-rate",
                    observed_at=observed_at - timedelta(minutes=minute),
                    value=minute,
                )
                for minute in (5, 4)
            ]
        )

        response = self._client().get(
            "/",
            query_string={
                "range": "24h",
                "series": '["camera-01","frame-rate"]',
            },
        )
        segments = re.findall(rb'<polyline points="([^"]+)"', response.data)
        x_values = [
            float(coordinate.split(b",", 1)[0])
            for coordinate in segments[0].split()
        ]

        self.assertEqual(len(segments), 1)
        self.assertGreater(max(x_values) - min(x_values), 100)

    def test_chart_x_axis_uses_the_combined_extent_for_two_series(self) -> None:
        writer = self._writer()
        writer.register_node("second-node", "remote")
        writer.register_instrument("camera-02", "second-node", "camera")
        writer.register_stream(
            StreamDefinition(
                instrument_id="camera-02",
                stream_key="frame-rate",
                value_type="number",
                unit="fps",
            )
        )
        observed_at = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id=instrument_id,
                    stream_key="frame-rate",
                    observed_at=observed_at - timedelta(minutes=minute),
                    value=minute,
                )
                for instrument_id, minutes in (
                    ("camera-01", (3, 2)),
                    ("camera-02", (5, 4, 3, 2)),
                )
                for minute in minutes
            ]
        )

        response = self._client().get(
            "/",
            query_string={
                "range": "24h",
                "series": '["camera-01","frame-rate"]',
                "compare": '["camera-02","frame-rate"]',
            },
        )
        segments = re.findall(rb'<polyline points="([^"]+)"', response.data)
        spans = [
            max(float(point.split(b",", 1)[0]) for point in segment.split())
            - min(float(point.split(b",", 1)[0]) for point in segment.split())
            for segment in segments
        ]

        self.assertEqual(len(spans), 2)
        self.assertGreater(spans[0], 100)
        self.assertLess(spans[0], 300)
        self.assertGreater(spans[1], 500)

    def test_trend_range_filters_samples_and_custom_range_is_preserved(self) -> None:
        writer = self._writer()
        local_now = datetime.now().astimezone()
        custom_day = local_now.date() - timedelta(days=3)
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id="camera-01",
                    stream_key="frame-rate",
                    observed_at=datetime.combine(
                        custom_day, time(hour=12), tzinfo=local_now.tzinfo
                    ),
                    value=111,
                ),
                ObservationRecord(
                    instrument_id="camera-01",
                    stream_key="frame-rate",
                    observed_at=datetime.now(timezone.utc) - timedelta(hours=1),
                    value=999,
                ),
            ]
        )
        client = self._client()
        selection = {"series": '["camera-01","frame-rate"]'}

        recent = client.get(
            "/", query_string={**selection, "range": "24h"}
        )
        self.assertEqual(recent.status_code, 200)
        self.assertIn(b">1000</span>", recent.data)
        self.assertNotIn(b">112</span>", recent.data)

        custom = client.get(
            "/",
            query_string={
                **selection,
                "range": "custom",
                "start_date": custom_day.isoformat(),
                "end_date": custom_day.isoformat(),
            },
        )
        self.assertEqual(custom.status_code, 200)
        self.assertIn(b">112</span>", custom.data)
        self.assertNotIn(b">1000</span>", custom.data)
        self.assertIn(b'value="custom" selected', custom.data)
        self.assertIn(
            f'value="{custom_day.isoformat()}"'.encode(), custom.data
        )

    def test_trend_range_is_limited_by_configured_retention(self) -> None:
        self._write_config(
            {
                "storage": {"database_path": str(self.database_path)},
                "acquisition": {"retention_days": 7},
            }
        )
        self._writer()

        response = self._client().get("/", query_string={"range": "30d"})

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b"Choose a range within the configured observation retention.",
            response.data,
        )
        self.assertNotIn(b'value="30d"', response.data)
        self.assertIn(b'value="24h" selected', response.data)

        overlong_custom_range = self._client().get(
            "/",
            query_string={
                "range": "custom",
                "start_date": (datetime.now().date() - timedelta(days=7)).isoformat(),
                "end_date": datetime.now().date().isoformat(),
            },
        )
        self.assertIn(
            b"Custom range cannot exceed 7 days of retained history.",
            overlong_custom_range.data,
        )

    def test_invalid_custom_range_reports_validation_error(self) -> None:
        self._writer()

        response = self._client().get(
            "/",
            query_string={
                "range": "custom",
                "start_date": "2025-02-02",
                "end_date": "2025-02-01",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Start date must be on or before end date.", response.data)
        self.assertIn(b'value="24h" selected', response.data)

    def test_empty_overview_renders_without_registered_instruments(self) -> None:
        SQLiteRecordWriter(self.database_path)

        response = self._client().get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No instruments are registered.", response.data)
        self.assertIn(b"No numeric streams are registered.", response.data)


class OperationsTests(WebTestCase):
    def test_operations_reports_observation_freshness_and_systemd_status(self) -> None:
        writer = SQLiteRecordWriter(self.database_path)
        writer.register_node("node-01", "remote")
        writer.register_instrument("reporting", "node-01", "generic")
        writer.register_instrument("stale", "node-01", "generic")
        writer.register_instrument("empty", "node-01", "generic")
        writer.register_node("disabled-node", "remote")
        writer.register_instrument("disabled", "disabled-node", "generic")
        writer.register_stream(
            StreamDefinition(
                instrument_id="reporting",
                stream_key="value",
                value_type="number",
            )
        )
        writer.register_stream(
            StreamDefinition(
                instrument_id="stale",
                stream_key="value",
                value_type="number",
            )
        )
        writer.register_stream(
            StreamDefinition(
                instrument_id="disabled",
                stream_key="value",
                value_type="number",
            )
        )
        writer.save_observations(
            [
                ObservationRecord(
                    instrument_id="reporting",
                    stream_key="value",
                    observed_at=datetime.now(timezone.utc),
                    value=1,
                ),
                ObservationRecord(
                    instrument_id="stale",
                    stream_key="value",
                    observed_at=datetime.now(timezone.utc) - timedelta(minutes=6),
                    value=2,
                ),
            ]
        )
        writer.disable_remote_node("disabled-node")

        response = self._client().get("/operations")

        self.assertEqual(response.status_code, 200)
        for expected in (
            b"Instrument health",
            b"reporting",
            b"Online",
            b"stale",
            b"Offline",
            b"empty",
            b"Awaiting data",
            b"disabled",
            b"Disabled",
            b"Services and timers",
            b"data-acquisition.service",
            b"active",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, response.data)
        self.assertNotIn(b"Streams</a>", response.data)

    def test_web_does_not_expose_record_write_endpoints(self) -> None:
        SQLiteRecordWriter(self.database_path)
        client = self._client()

        self.assertEqual(client.post("/operations").status_code, 405)
        self.assertEqual(client.post("/api/observations", json={}).status_code, 404)
        self.assertEqual(client.post("/api/instruments", json={}).status_code, 404)


class AuthenticationTests(WebTestCase):
    def test_login_card_is_centered_and_constrained_on_mobile(self) -> None:
        response = self._create_app().test_client().get("/login")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"grid min-h-screen place-items-center", response.data)
        self.assertIn(b"w-full max-w-sm", response.data)

    def test_dashboard_and_operations_are_public(self) -> None:
        SQLiteRecordWriter(self.database_path)
        client = self._create_app().test_client()

        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/operations").status_code, 200)

    def test_dashboard_renders_without_credentials(self) -> None:
        SQLiteRecordWriter(self.database_path)
        app = self._create_app(
            WEB_ADMIN_USERNAME=None,
            WEB_ADMIN_PASSWORD=None,
            SECRET_KEY=None,
        )

        self.assertEqual(app.test_client().get("/").status_code, 200)

    def test_missing_database_and_schema_errors_are_service_unavailable(self) -> None:
        client = self._client()

        missing = client.get("/")
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(missing.json["error"]["code"], "database_unavailable")

        SQLiteRecordWriter(self.database_path)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE schema_version SET version = ?", (SCHEMA_VERSION + 1,)
            )
        unsupported = client.get("/")
        self.assertEqual(unsupported.status_code, 503)
        self.assertEqual(unsupported.json["error"]["code"], "schema_version_mismatch")


class MetadataEditingTests(WebTestCase):
    def test_node_and_instrument_metadata_updates_require_authentication_and_csrf(self) -> None:
        self._writer()
        client = self._create_app().test_client()

        unauthenticated = client.post(
            "/configuration/instruments/camera-01",
            data={"display_name": "Camera", "location_id": "entry"},
        )
        self.assertEqual(unauthenticated.status_code, 401)

        login_page = client.get("/login")
        csrf = self._csrf(login_page)
        wrong_password = client.post(
            "/login",
            data={
                "username": "test-admin",
                "password": "wrong",
                "csrf_token": csrf,
            },
        )
        self.assertEqual(wrong_password.status_code, 401)
        self.assertEqual(
            client.post(
                "/login",
                data={
                    "username": "test-admin",
                    "password": "test-password",
                    "csrf_token": csrf,
                },
            ).status_code,
            303,
        )
        self.assertEqual(
            client.post(
                "/configuration/instruments/camera-01",
                data={"display_name": "Camera", "location_id": "entry"},
            ).status_code,
            400,
        )

        csrf = self._csrf(client.get("/"))
        node_update = client.post(
            "/configuration/nodes/camera-node",
            data={
                "display_name": "Acquisition node",
                "location_id": "utility-room",
                "csrf_token": csrf,
            },
        )
        instrument_update = client.post(
            "/configuration/instruments/camera-01",
            data={
                "display_name": "Door camera",
                "location_id": "entry",
                "csrf_token": csrf,
            },
        )

        self.assertEqual(node_update.status_code, 303)
        self.assertEqual(instrument_update.status_code, 303)
        overview = client.get("/").data
        self.assertIn(b"Acquisition node", overview)
        self.assertIn(b"Door camera", overview)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            node = connection.execute(
                "SELECT display_name, location_id FROM nodes WHERE node_id = 'camera-node'"
            ).fetchone()
            instrument = connection.execute(
                "SELECT display_name, location_id FROM instruments WHERE instrument_id = 'camera-01'"
            ).fetchone()
        self.assertEqual(node, ("Acquisition node", "utility-room"))
        self.assertEqual(instrument, ("Door camera", "entry"))

    def test_blank_metadata_resets_to_system_identity_and_unassigned(self) -> None:
        self._writer()
        client = self._client()
        csrf = self._csrf(client.get("/"))

        response = client.post(
            "/configuration/instruments/camera-01",
            data={"display_name": " ", "location_id": "", "csrf_token": csrf},
        )

        self.assertEqual(response.status_code, 303)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            instrument = connection.execute(
                "SELECT display_name, location_id FROM instruments WHERE instrument_id = 'camera-01'"
            ).fetchone()
        self.assertEqual(instrument, (None, "unassigned"))
        self.assertIn(b"camera-01", client.get("/").data)

    def test_metadata_fields_enforce_storage_bounds(self) -> None:
        self._writer()
        client = self._client()
        csrf = self._csrf(client.get("/"))

        response = client.post(
            "/configuration/instruments/camera-01",
            data={
                "display_name": "x" * 129,
                "location_id": "entry",
                "csrf_token": csrf,
            },
        )

        self.assertEqual(response.status_code, 400)


class StatusConfigTests(WebTestCase):
    def test_stale_after_defaults_to_five_minutes(self) -> None:
        app = self._create_app(
            WEB_ADMIN_USERNAME=None,
            WEB_ADMIN_PASSWORD=None,
            SECRET_KEY=None,
        )
        self.assertEqual(app.config["STALE_AFTER"], timedelta(minutes=5))

    def test_stale_after_reads_the_status_section(self) -> None:
        self._write_config({"status": {"stale_after_minutes": 12}})
        app = self._create_app(
            WEB_ADMIN_USERNAME=None,
            WEB_ADMIN_PASSWORD=None,
            SECRET_KEY=None,
        )
        self.assertEqual(app.config["STALE_AFTER"], timedelta(minutes=12))

    def test_database_path_reads_the_storage_section(self) -> None:
        self._write_config({"storage": {"database_path": "data/platform.sqlite3"}})
        app = self._create_app(
            WEB_ADMIN_USERNAME=None,
            WEB_ADMIN_PASSWORD=None,
            SECRET_KEY=None,
        )
        self.assertEqual(app.config["DATABASE_PATH"], Path("data/platform.sqlite3"))

    def test_stale_after_must_be_a_positive_integer(self) -> None:
        for value in ("5", 2.5, True, 0):
            with self.subTest(value=value):
                with self.assertRaises(InvalidStatusConfiguration):
                    self._write_config({"status": {"stale_after_minutes": value}})
                    self._create_app(
                        WEB_ADMIN_USERNAME=None,
                        WEB_ADMIN_PASSWORD=None,
                        SECRET_KEY=None,
                    )


if __name__ == "__main__":
    unittest.main()
