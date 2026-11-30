import hmac
import json
import logging
import secrets
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pydantic import ValidationError

from weather_station.acquisition.errors import (
    InvalidDeviceId,
    InvalidSensorConfiguration,
    InvalidSensorId,
    InvalidSensorKey,
    SensorNotRegistered,
)
from weather_station.acquisition.ingest.senml import parse_senml_measurement
from weather_station.acquisition.recording import RecordingService
from weather_station.shared.errors import (
    DeviceRegistrationConflict,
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
MAX_SENSORS_PER_DEVICE = 16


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
            device_id = self._authenticated_device_id()
        except WeatherStationError:
            logging.exception("Failed to authenticate a remote device")
            self._respond(503, {"error": "device authentication failed"})
            return
        if device_id is None:
            self._respond(401, {"error": "unauthorized"})
            return

        payload = self._read_json_document()
        if payload is None:
            return
        try:
            sensor_records = _parse_sensor_records(payload)
        except (KeyError, TypeError, ValueError, ValidationError):
            self._respond(400, {"error": "invalid measurement payload"})
            return

        measurements: list[Measurement] = []
        try:
            for sensor_id, records in sensor_records:
                sensor_type = self.server.recorder.sensor_type_for_device(device_id, sensor_id)
                measurements.extend(
                    parse_senml_measurement(sensor_id, sensor_type, record)
                    for record in records
                )
        except SensorNotRegistered:
            self._respond(403, {"error": "sensor is not registered to this device"})
            return
        except (InvalidMeasurementUnit, UnknownProperty) as error:
            self._respond(422, {"error": str(error)})
            return
        except (TypeError, ValueError, ValidationError):
            self._respond(400, {"error": "invalid measurement payload"})
            return

        try:
            stored = self.server.recorder.record_many_for_device(device_id, measurements)
        except SensorNotRegistered:
            self._respond(403, {"error": "sensor is not registered to this device"})
            return
        except (InvalidMeasurementUnit, UnknownProperty) as error:
            self._respond(422, {"error": str(error)})
            return
        except MeasurementIdentityConflict as error:
            self._respond(409, {"error": str(error)})
            return
        except WeatherStationError:
            logging.exception("Failed to store remote device readings")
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
            device_id, sensors = _parse_enrollment(payload)
        except (KeyError, TypeError, ValueError):
            self._respond(400, {"error": "invalid enrollment payload"})
            return

        credential = secrets.token_urlsafe(32)
        try:
            registered_sensors = self.server.recorder.enroll_remote_device(
                device_id, sensors, credential
            )
        except (InvalidDeviceId, InvalidSensorId, InvalidSensorKey) as error:
            self._respond(400, {"error": str(error)})
            return
        except UnknownSensorType as error:
            self._respond(422, {"error": str(error)})
            return
        except (DeviceRegistrationConflict, SensorRegistrationConflict) as error:
            self._respond(409, {"error": str(error)})
            return
        except WeatherStationError:
            logging.exception("Failed to register a remote device")
            self._respond(503, {"error": "device registration failed"})
            return

        self._respond(
            201,
            {
                "device_id": device_id,
                "credential": credential,
                "sensors": [
                    {"sensor_key": sensor_key, "sensor_id": sensor_id}
                    for sensor_key, sensor_id in registered_sensors
                ],
            },
        )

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

    def _authenticated_device_id(self) -> str | None:
        token = self._bearer_token()
        if token is None:
            return None
        return self.server.recorder.authenticate_remote_device(token)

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


def _parse_enrollment(payload: dict[str, object]) -> tuple[str, list[tuple[str, str]]]:
    if set(payload) != {"device_id", "sensors"}:
        raise ValueError("enrollment requires only device_id and sensors")
    device_id = payload["device_id"]
    sensor_entries = payload["sensors"]
    if not isinstance(device_id, str) or not 1 <= len(device_id) <= 128:
        raise ValueError("device_id must be a non-empty string of at most 128 characters")
    if device_id != device_id.strip():
        raise ValueError("device_id must not have surrounding whitespace")
    if (
        not isinstance(sensor_entries, list)
        or not 1 <= len(sensor_entries) <= MAX_SENSORS_PER_DEVICE
    ):
        raise ValueError("sensors must be a non-empty bounded array")

    sensors: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    for entry in sensor_entries:
        if not isinstance(entry, dict) or set(entry) != {"sensor_key", "sensor_type"}:
            raise ValueError("each sensor requires only sensor_key and sensor_type")
        sensor_key = entry["sensor_key"]
        sensor_type = entry["sensor_type"]
        if not isinstance(sensor_key, str) or not 1 <= len(sensor_key) <= 128:
            raise ValueError("sensor_key must be a non-empty string of at most 128 characters")
        if sensor_key != sensor_key.strip():
            raise ValueError("sensor_key must not have surrounding whitespace")
        if not isinstance(sensor_type, str) or not 1 <= len(sensor_type) <= 64:
            raise ValueError("sensor_type must be a non-empty string of at most 64 characters")
        if sensor_key in seen_keys:
            raise ValueError("sensor_key values must be unique within a device")
        seen_keys.add(sensor_key)
        sensors.append((sensor_key, sensor_type))
    return device_id, sensors


def _parse_sensor_records(
    payload: dict[str, object],
) -> list[tuple[str, list[dict[str, object]]]]:
    if set(payload) != {"sensors"}:
        raise ValueError("payload must contain only sensors")
    sensor_entries = payload["sensors"]
    if (
        not isinstance(sensor_entries, list)
        or not 1 <= len(sensor_entries) <= MAX_SENSORS_PER_DEVICE
    ):
        raise ValueError("sensors must be a non-empty bounded array")

    sensors: list[tuple[str, list[dict[str, object]]]] = []
    seen_sensors: set[str] = set()
    measurement_count = 0
    for entry in sensor_entries:
        if not isinstance(entry, dict) or set(entry) != {"sensor_id", "measurements"}:
            raise ValueError("each sensor requires only sensor_id and measurements")
        sensor_id = entry["sensor_id"]
        readings = entry["measurements"]
        if not isinstance(sensor_id, str) or not 1 <= len(sensor_id) <= 128:
            raise ValueError("sensor_id must be a non-empty string of at most 128 characters")
        if sensor_id != sensor_id.strip() or sensor_id in seen_sensors:
            raise ValueError("sensor_id must be unique and have no surrounding whitespace")
        if not isinstance(readings, list) or not readings:
            raise ValueError("each sensor must contain at least one measurement")
        seen_sensors.add(sensor_id)
        records: list[dict[str, object]] = []
        for reading in readings:
            if not isinstance(reading, dict):
                raise ValueError("measurements must be objects")
            records.append(reading)
            measurement_count += 1
            if measurement_count > MAX_MEASUREMENTS_PER_REQUEST:
                raise ValueError("too many measurements in request")
        sensors.append((sensor_id, records))
    return sensors
