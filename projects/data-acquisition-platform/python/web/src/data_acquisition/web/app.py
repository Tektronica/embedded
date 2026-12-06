import hmac
import os
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

from flask import (
    Flask,
    Response,
    abort,
    current_app,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.wrappers import Response as WerkzeugResponse

from data_acquisition.shared.contracts import ConfigurationWriter, RecordReader
from data_acquisition.shared.db.sqlite_configuration_writer import SQLiteConfigurationWriter
from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.settings import (
    DEFAULT_CONFIG_PATH,
    database_path,
    load_config,
    load_env,
    read_retention_days,
    read_stale_after_minutes,
    read_unit_system,
)
from data_acquisition.shared.units import UNIT_SYSTEMS, unit_system_for_code
from data_acquisition.web.assemblers.health import InstrumentHealthAssembler
from data_acquisition.web.assemblers.overview import OverviewAssembler
from data_acquisition.web.assemblers.trends import TrendAssembler
from data_acquisition.web.errors import register_error_handlers
from data_acquisition.web.systemd_status import SystemdStatusProvider, SystemdStatusReader

TEMPERATURE_UNIT_COOKIE = "temperature_unit"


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
        RETENTION_DAYS=read_retention_days(document),
        DEFAULT_TEMPERATURE_UNIT=read_unit_system(document),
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
    app.extensions["overview_assembler"] = OverviewAssembler(reader, app.config["STALE_AFTER"])
    app.extensions["trend_assembler"] = TrendAssembler(reader)
    app.extensions["instrument_health_assembler"] = InstrumentHealthAssembler(
        reader, app.config["STALE_AFTER"]
    )
    app.extensions["systemd_status_reader"] = systemd_status_reader or SystemdStatusReader()
    register_error_handlers(app)

    @app.get("/")
    def dashboard() -> Response:
        temperature_unit = (
            unit_system_for_code(request.cookies.get(TEMPERATURE_UNIT_COOKIE))
            or app.config["DEFAULT_TEMPERATURE_UNIT"]
        )
        view = _overview_assembler().assemble(units=temperature_unit)
        trends = _trend_assembler().assemble(
            request.args.get("series") or None,
            request.args.get("compare") or None,
            view.streams,
            tuple(item.record for item in view.instruments),
            view.nodes,
            range_key=request.args.get("range"),
            custom_start_date=request.args.get("start_date"),
            custom_end_date=request.args.get("end_date"),
            retention_days=app.config["RETENTION_DAYS"],
            units=temperature_unit,
        )
        authenticated = bool(session.get("operator_authenticated"))
        return make_response(
            render_template(
                "overview.html",
                view=view,
                trends=trends,
                editing_enabled=app.config["METADATA_EDITING_ENABLED"],
                authenticated=authenticated,
                csrf_token=_csrf_token() if authenticated else None,
                temperature_unit=temperature_unit,
                unit_systems=UNIT_SYSTEMS,
            )
        )

    @app.get("/temperature-unit/<code>")
    def set_temperature_unit(code: str) -> Response | WerkzeugResponse:
        if unit_system_for_code(code) is None:
            abort(400)
        response = redirect(_dashboard_url_with_args(), code=303)
        response.set_cookie(
            TEMPERATURE_UNIT_COOKIE,
            code,
            max_age=int(timedelta(days=365).total_seconds()),
            samesite="Lax",
        )
        return response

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

    @app.post("/configuration/instruments/<instrument_id>")
    def update_instrument_metadata(instrument_id: str) -> Response | WerkzeugResponse:
        _require_operator()
        _validate_csrf_token()
        display_name, location_id = _metadata_form()
        if not _configuration_writer().set_instrument_metadata(
            instrument_id, display_name, location_id
        ):
            abort(404)
        return redirect(url_for("dashboard"), code=303)

    @app.get("/operations")
    def operations() -> Response:
        return make_response(
            render_template(
                "health.html",
                instruments=_instrument_health_assembler().assemble(),
                units=_systemd_status_reader().statuses(),
            )
        )

    return app


def _dashboard_url_with_args() -> str:
    query = request.query_string.decode("utf-8")
    base = url_for("dashboard")
    return f"{base}?{query}" if query else base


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


def _reader() -> RecordReader:
    return cast(RecordReader, current_app.extensions["record_reader"])


def _overview_assembler() -> OverviewAssembler:
    return cast(OverviewAssembler, current_app.extensions["overview_assembler"])


def _trend_assembler() -> TrendAssembler:
    return cast(TrendAssembler, current_app.extensions["trend_assembler"])


def _instrument_health_assembler() -> InstrumentHealthAssembler:
    return cast(
        InstrumentHealthAssembler, current_app.extensions["instrument_health_assembler"]
    )


def _systemd_status_reader() -> SystemdStatusProvider:
    return cast(SystemdStatusProvider, current_app.extensions["systemd_status_reader"])
