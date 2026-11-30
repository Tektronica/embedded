import hmac
import json
import logging
import secrets
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pydantic import ValidationError

from weather_station.acquisition.errors import InvalidSensorConfiguration, InvalidSensorId
from weather_station.acquisition.recording import RecordingService
from weather_station.shared.errors import (
    InvalidMeasurementUnit,
    MeasurementIdentityConflict,
    SensorRegistrationConflict,
    UnknownProperty,
    UnknownSensorType,
    WeatherStationError,
)
from weather_station.shared.measurements import Measurement

PAIRING_TOKEN_ENV = "WEATHER_SENSOR_PAIRING_TOKEN"
MAX_BODY_BYTES = 16_384
MAX_MEASUREMENTS_PER_REQUEST = 32


def load_pairing_token(environment: Mapping[str, str]) -> str | None:
    token = environment.get(PAIRING_TOKEN_ENV)
    if token is not None and (len(token) < 32 or token != token.strip()):
        raise InvalidSensorConfiguration(
            f"{PAIRING_TOKEN_ENV} must contain at least 32 characters with no surrounding whitespace"
        )
    return token


class RemotePushHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        recorder: RecordingService,
        pairing_token: str | None,
    ) -> None:
        self.recorder = recorder
        self.pairing_token = pairing_token
        super().__init__(server_address, RemotePushRequestHandler)


class RemotePushRequestHandler(BaseHTTPRequestHandler):
    server: RemotePushHTTPServer

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(10)

    def do_POST(self) -> None:
        if self.path == "/v1/enroll":
            self._enroll()
            return
        if self.path != "/v1/readings":
            self._respond(404, {"error": "not found"})
            return

        try:
            sensor_id = self._authenticated_sensor_id()
        except WeatherStationError:
            logging.exception("Failed to authenticate a remote sensor")
            self._respond(503, {"error": "sensor authentication failed"})
            return
        if sensor_id is None:
            self._respond(401, {"error": "unauthorized"})
            return

        payload = self._read_json_document()
        if payload is None:
            return
        try:
            measurements = _parse_measurements(payload, sensor_id)
        except (KeyError, TypeError, ValueError, ValidationError):
            self._respond(400, {"error": "invalid measurement payload"})
            return

        try:
            stored = self.server.recorder.record_many(measurements)
        except (InvalidMeasurementUnit, UnknownProperty) as error:
            self._respond(422, {"error": str(error)})
            return
        except MeasurementIdentityConflict as error:
            self._respond(409, {"error": str(error)})
            return
        except WeatherStationError:
            logging.exception("Failed to store a remote sensor reading")
            self._respond(503, {"error": "measurement storage failed"})
            return

        self._respond(202, {"stored": stored})

    def _enroll(self) -> None:
        pairing_token = self.server.pairing_token
        if pairing_token is None:
            self._respond(503, {"error": "sensor pairing is disabled"})
            return
        presented_token = self._bearer_token()
        if presented_token is None or not hmac.compare_digest(
            presented_token, pairing_token
        ):
            self._respond(401, {"error": "unauthorized"})
            return

        payload = self._read_json_document()
        if payload is None:
            return
        try:
            sensor_id, sensor_type = _parse_enrollment(payload)
        except (KeyError, TypeError, ValueError):
            self._respond(400, {"error": "invalid enrollment payload"})
            return

        credential = secrets.token_urlsafe(32)
        try:
            self.server.recorder.enroll_remote_sensor(sensor_id, sensor_type, credential)
        except InvalidSensorId as error:
            self._respond(400, {"error": str(error)})
            return
        except UnknownSensorType as error:
            self._respond(422, {"error": str(error)})
            return
        except SensorRegistrationConflict as error:
            self._respond(409, {"error": str(error)})
            return
        except WeatherStationError:
            logging.exception("Failed to register a remote sensor")
            self._respond(503, {"error": "sensor registration failed"})
            return

        self._respond(201, {"sensor_id": sensor_id, "credential": credential})

    def _read_json_document(self) -> dict[str, object] | None:
        if self.headers.get_content_type() != "application/json":
            self._respond(415, {"error": "content type must be application/json"})
            return None
        if self.headers.get("Transfer-Encoding") is not None:
            self._respond(400, {"error": "transfer encoding is not supported"})
            return None

        try:
            content_length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._respond(411, {"error": "content length is required"})
            return None
        if content_length <= 0:
            self._respond(400, {"error": "request body is empty"})
            return None
        if content_length > MAX_BODY_BYTES:
            self._respond(413, {"error": "request body is too large"})
            return None

        body = self.rfile.read(content_length)
        if len(body) != content_length:
            self._respond(400, {"error": "incomplete request body"})
            return None
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._respond(400, {"error": "invalid JSON"})
            return None
        if not isinstance(payload, dict):
            self._respond(400, {"error": "request body must be an object"})
            return None
        return payload

    def _authenticated_sensor_id(self) -> str | None:
        token = self._bearer_token()
        if token is None:
            return None
        return self.server.recorder.authenticate_remote_sensor(token)

    def _bearer_token(self) -> str | None:
        authorization = self.headers.get("Authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.casefold() != "bearer" or not token:
            return None
        return token

    def _respond(self, status: int, document: dict[str, object]) -> None:
        body = json.dumps(document).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def log_message(self, format_string: str, *args: object) -> None:
        logging.info("Remote sensor HTTP request: %s", format_string % args)


def _parse_enrollment(payload: dict[str, object]) -> tuple[str, str]:
    if set(payload) != {"sensor_id", "sensor_type"}:
        raise ValueError("enrollment requires only sensor_id and sensor_type")
    sensor_id = payload["sensor_id"]
    sensor_type = payload["sensor_type"]
    if not isinstance(sensor_id, str) or not 1 <= len(sensor_id) <= 128:
        raise ValueError("sensor_id must be a non-empty string of at most 128 characters")
    if sensor_id != sensor_id.strip():
        raise ValueError("sensor_id must not have surrounding whitespace")
    if not isinstance(sensor_type, str) or not 1 <= len(sensor_type) <= 64:
        raise ValueError("sensor_type must be a non-empty string of at most 64 characters")
    return sensor_id, sensor_type


def _parse_measurements(payload: dict[str, object], sensor_id: str) -> list[Measurement]:
    if set(payload) != {"measurements"}:
        raise ValueError("payload must contain only measurements")
    readings = payload["measurements"]
    if not isinstance(readings, list) or not 1 <= len(readings) <= MAX_MEASUREMENTS_PER_REQUEST:
        raise ValueError("measurements must be a non-empty bounded array")

    required = {"id", "observed_at", "property_id", "value", "unit"}
    allowed = required | {"quality", "uncertainty"}
    measurements: list[Measurement] = []
    for reading in readings:
        if not isinstance(reading, dict) or not required <= reading.keys() or reading.keys() - allowed:
            raise ValueError("measurement fields are invalid")
        value = reading["value"]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("measurement value must be numeric")
        measurements.append(Measurement(sensor_id=sensor_id, **reading))
    return measurements
