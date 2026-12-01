import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast

from flask import (
    Flask,
    Response,
    abort,
    current_app,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.wrappers import Response as WerkzeugResponse

from data_acquisition.shared.contracts import ConfigurationWriter, MeasurementReader
from data_acquisition.shared.db.sqlite_configuration_writer import SQLiteConfigurationWriter
from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.registry import get_sensor_definition
from data_acquisition.shared.settings import (
    DEFAULT_CONFIG_PATH,
    database_path,
    load_config,
    load_env,
    read_stale_after_minutes,
    read_unit_system,
)
from data_acquisition.web.assemblers.dashboard import DashboardAssembler
from data_acquisition.web.assemblers.health import DeviceHealthAssembler
from data_acquisition.web.assemblers.measurement import MeasurementAssembler
from data_acquisition.web.assemblers.overview import OverviewAssembler
from data_acquisition.web.assemblers.sensor import SensorAssembler
from data_acquisition.web.errors import register_error_handlers
from data_acquisition.web.systemd_status import SystemdStatusProvider, SystemdStatusReader
from data_acquisition.web.unit_preference import UNIT_COOKIE, UNIT_COOKIE_MAX_AGE, resolve_unit


def create_app(
    test_config: dict[str, Any] | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    systemd_status_reader: SystemdStatusProvider | None = None,
) -> Flask:
    load_env()
    secure_cookie_setting = os.getenv("WEB_COOKIE_SECURE", "false").strip().lower()
    if secure_cookie_setting not in {"0", "1", "false", "true", "no", "yes"}:
        raise ValueError("WEB_COOKIE_SECURE must be true or false")
    app = Flask(__name__)
    document = load_config(config_path)
    app.config.from_mapping(
        DATABASE_PATH=database_path(config_path),
        STALE_AFTER=timedelta(minutes=read_stale_after_minutes(document)),
        DEFAULT_UNIT_SYSTEM=read_unit_system(document),
        WEB_ADMIN_USERNAME=os.getenv("WEB_ADMIN_USERNAME"),
        WEB_ADMIN_PASSWORD=os.getenv("WEB_ADMIN_PASSWORD"),
        SECRET_KEY=os.getenv("WEB_SESSION_SECRET"),
        SESSION_COOKIE_SECURE=secure_cookie_setting in {"1", "true", "yes"},
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    if test_config:
        app.config.update(test_config)
    username = app.config["WEB_ADMIN_USERNAME"]
    password = app.config["WEB_ADMIN_PASSWORD"]
    secret_key = app.config["SECRET_KEY"]
    if username is not None and not isinstance(username, str):
        raise ValueError("WEB_ADMIN_USERNAME must be a string")
    if password is not None and not isinstance(password, str):
        raise ValueError("WEB_ADMIN_PASSWORD must be a string")
    if secret_key is not None and not isinstance(secret_key, str):
        raise ValueError("WEB_SESSION_SECRET must be a string")
    configured_credentials = (username, password, secret_key)
    if any(configured_credentials) and not all(configured_credentials):
        raise ValueError(
            "WEB_ADMIN_USERNAME, WEB_ADMIN_PASSWORD, and WEB_SESSION_SECRET "
            "must be configured together"
        )
    if username is not None and not username.strip():
        raise ValueError("WEB_ADMIN_USERNAME must not be empty")
    if secret_key and len(secret_key) < 32:
        raise ValueError("WEB_SESSION_SECRET must contain at least 32 characters")
    app.config["METADATA_EDITING_ENABLED"] = all(configured_credentials)

    reader = SQLiteRecordReader(app.config["DATABASE_PATH"])
    app.extensions["record_reader"] = reader
    app.extensions["configuration_writer"] = SQLiteConfigurationWriter(
        app.config["DATABASE_PATH"]
    )
    app.extensions["dashboard_assembler"] = DashboardAssembler(reader, app.config["STALE_AFTER"])
    app.extensions["overview_assembler"] = OverviewAssembler(reader, app.config["STALE_AFTER"])
    app.extensions["device_health_assembler"] = DeviceHealthAssembler(reader, app.config["STALE_AFTER"])
    app.extensions["systemd_status_reader"] = systemd_status_reader or SystemdStatusReader()
    register_error_handlers(app)

    @app.before_request
    def require_dashboard_authentication() -> Response | WerkzeugResponse | None:
        if request.endpoint == "static":
            return None
        if not app.config["METADATA_EDITING_ENABLED"]:
            abort(503)
        if request.endpoint in {"login", "authenticate"}:
            return None
        if session.get("operator_authenticated"):
            return None
        if request.method == "GET" and not request.path.startswith("/api/"):
            return redirect(url_for("login"))
        abort(401)

    @app.get("/")
    def dashboard() -> Response:
        view = _overview_assembler().assemble()
        authenticated = bool(session.get("operator_authenticated"))
        return make_response(
            render_template(
                "overview.html",
                view=view,
                editing_enabled=app.config["METADATA_EDITING_ENABLED"],
                authenticated=authenticated,
                csrf_token=_csrf_token() if authenticated else None,
            )
        )

    @app.get("/login")
    def login() -> Response | WerkzeugResponse:
        _require_editing_enabled()
        if session.get("operator_authenticated"):
            return redirect(url_for("dashboard"))
        return make_response(render_template("login.html", csrf_token=_csrf_token()))

    @app.post("/login")
    def authenticate() -> Response | WerkzeugResponse:
        _require_editing_enabled()
        _validate_csrf_token()
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        configured_username = str(app.config["WEB_ADMIN_USERNAME"])
        configured_password = str(app.config["WEB_ADMIN_PASSWORD"])
        username_matches = hmac.compare_digest(
            username.encode("utf-8"), configured_username.encode("utf-8")
        )
        password_matches = hmac.compare_digest(
            password.encode("utf-8"), configured_password.encode("utf-8")
        )
        if not username_matches or not password_matches:
            return make_response(
                render_template(
                    "login.html", csrf_token=_csrf_token(), error="Invalid password"
                ),
                401,
            )
        session.clear()
        session["operator_authenticated"] = True
        session.permanent = True
        _csrf_token()
        return redirect(url_for("dashboard"), code=303)

    @app.post("/logout")
    def logout() -> Response | WerkzeugResponse:
        _require_operator()
        _validate_csrf_token()
        session.clear()
        return redirect(url_for("dashboard"), code=303)

    @app.post("/configuration/nodes/<node_id>")
    def update_node_metadata(node_id: str) -> Response | WerkzeugResponse:
        _require_operator()
        _validate_csrf_token()
        display_name, location_id = _metadata_form()
        if not _configuration_writer().set_node_metadata(
            node_id, display_name, location_id
        ):
            abort(404)
        return redirect(url_for("dashboard"), code=303)

    @app.post("/configuration/devices/<device_id>")
    def update_device_metadata(device_id: str) -> Response | WerkzeugResponse:
        _require_operator()
        _validate_csrf_token()
        display_name, location_id = _metadata_form()
        if not _configuration_writer().set_device_metadata(
            device_id, display_name, location_id
        ):
            abort(404)
        return redirect(url_for("dashboard"), code=303)

    @app.get("/streams")
    def streams() -> Response:
        choice = resolve_unit(
            request.args.get("unit"),
            request.cookies.get(UNIT_COOKIE),
            app.config["DEFAULT_UNIT_SYSTEM"],
        )
        view = _dashboard_assembler().assemble(
            request.args.get("sensor_id"),
            request.args.get("property"),
            choice.system,
        )
        response = make_response(render_template("dashboard.html", view=view))
        response.vary.add("Cookie")
        if choice.from_query:
            response.set_cookie(
                UNIT_COOKIE,
                choice.system.code,
                max_age=UNIT_COOKIE_MAX_AGE,
                samesite="Lax",
                httponly=True,
            )
        return response

    @app.get("/operations")
    def operations() -> Response:
        return make_response(
            render_template(
                "health.html",
                devices=_device_health_assembler().assemble(),
                units=_systemd_status_reader().statuses(),
            )
        )

    @app.get("/api/readings")
    def latest_readings() -> Any:
        return jsonify(
            [MeasurementAssembler.stored_to_json(item) for item in _reader().latest()]
        )

    @app.get("/api/series/<sensor_id>")
    def sensor_series(sensor_id: str) -> Any:
        sensor_type = _reader().sensor_type(sensor_id)
        if sensor_type is None:
            abort(404)
        definition = get_sensor_definition(sensor_type)
        property_key = request.args.get("property")
        property_definition = next(
            (item for item in definition.properties if item.key == property_key),
            None,
        )
        if property_definition is None:
            abort(404)
        history = _reader().series(
            sensor_id,
            property_definition.property_id,
            _thirty_days_ago(),
        )
        return jsonify(
            sensor_id=sensor_id,
            property_id=property_definition.property_id,
            unit=property_definition.si_unit,
            measurements=[
                MeasurementAssembler.to_json(item.measurement) for item in history
            ],
        )

    @app.get("/api/sensor-types")
    def sensor_types() -> Any:
        return jsonify(SensorAssembler.catalog_to_json())

    return app


def _require_editing_enabled() -> None:
    if not current_app.config["METADATA_EDITING_ENABLED"]:
        abort(503)


def _require_operator() -> None:
    _require_editing_enabled()
    if not session.get("operator_authenticated"):
        abort(401)


def _csrf_token() -> str:
    token = session.get("csrf_token")
    if not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def _validate_csrf_token() -> None:
    expected = session.get("csrf_token")
    supplied = request.form.get("csrf_token", "")
    if (
        not isinstance(expected, str)
        or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))
    ):
        abort(400)


def _metadata_form() -> tuple[str | None, str]:
    display_name = request.form.get("display_name", "").strip()
    location_id = request.form.get("location_id", "").strip()
    if (
        len(display_name) > 128
        or len(location_id) > 128
        or "\x00" in display_name
        or "\x00" in location_id
    ):
        abort(400)
    return display_name or None, location_id or "unassigned"


def _configuration_writer() -> ConfigurationWriter:
    return cast(
        ConfigurationWriter, current_app.extensions["configuration_writer"]
    )


def _reader() -> MeasurementReader:
    return cast(MeasurementReader, current_app.extensions["record_reader"])


def _dashboard_assembler() -> DashboardAssembler:
    return cast(DashboardAssembler, current_app.extensions["dashboard_assembler"])


def _overview_assembler() -> OverviewAssembler:
    return cast(OverviewAssembler, current_app.extensions["overview_assembler"])


def _device_health_assembler() -> DeviceHealthAssembler:
    return cast(DeviceHealthAssembler, current_app.extensions["device_health_assembler"])


def _systemd_status_reader() -> SystemdStatusProvider:
    return cast(SystemdStatusProvider, current_app.extensions["systemd_status_reader"])


def _thirty_days_ago() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=30)
