import hmac
import json
import logging
import secrets
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pydantic import ValidationError

from data_acquisition.acquisition.errors import (
    InvalidNodeId,
    InvalidInstrumentConfiguration,
    InvalidInstrumentId,
    InvalidInstrumentKey,
    InstrumentNotRegistered,
)
from data_acquisition.acquisition.ingest.senml import parse_senml_observation
from data_acquisition.acquisition.recording import RecordingService
from data_acquisition.shared.errors import (
    InstrumentRegistrationConflict,
    NodeRegistrationConflict,
    InvalidStreamUnit,
    RecordIdentityConflict,
    StreamDefinitionConflict,
    UnknownStream,
    UnknownInstrumentType,
    PlatformError,
)
from data_acquisition.shared.records import ObservationRecord

PAIRING_TOKEN_ENV = "ACQUISITION_PAIRING_TOKEN"
MAX_BODY_BYTES = 16_384
MAX_OBSERVATIONS_PER_REQUEST = 32
MAX_INSTRUMENTS_PER_NODE = 16


def load_pairing_token(environment: Mapping[str, str]) -> str | None:
    token = environment.get(PAIRING_TOKEN_ENV)
    if token is not None and (len(token) < 32 or token != token.strip()):
        raise InvalidInstrumentConfiguration(
            f"{PAIRING_TOKEN_ENV} must contain at least 32 characters with no surrounding whitespace"
        )
    return token


class RemoteIngestHTTPServer(ThreadingHTTPServer):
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
        super().__init__(server_address, RemoteIngestRequestHandler)


class RemoteIngestRequestHandler(BaseHTTPRequestHandler):
    server: RemoteIngestHTTPServer

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(10)

    def do_POST(self) -> None:
        if self.path == "/v1/enroll":
            self._enroll()
            return
        if self.path != "/v1/observations":
            self._respond(404, {"error": "not found"})
            return

        try:
            node_id = self._authenticated_node_id()
        except PlatformError:
            logging.exception("Failed to authenticate a remote node")
            self._respond(503, {"error": "node authentication failed"})
            return
        if node_id is None:
            self._respond(401, {"error": "unauthorized"})
            return

        payload = self._read_json_document()
        if payload is None:
            return
        try:
            instrument_records = _parse_instrument_observations(payload)
        except (KeyError, TypeError, ValueError, ValidationError):
            self._respond(400, {"error": "invalid observation payload"})
            return

        observations: list[ObservationRecord] = []
        try:
            for instrument_id, records in instrument_records:
                instrument_type = self.server.recorder.instrument_type_for_node(
                    node_id, instrument_id
                )
                observations.extend(
                    parse_senml_observation(instrument_id, instrument_type, record)
                    for record in records
                )
        except InstrumentNotRegistered:
            self._respond(403, {"error": "instrument is not registered to this node"})
            return
        except (InvalidStreamUnit, UnknownStream) as error:
            self._respond(422, {"error": str(error)})
            return
        except (TypeError, ValueError, ValidationError):
            self._respond(400, {"error": "invalid observation payload"})
            return

        try:
            stored = self.server.recorder.record_observations_for_node(node_id, observations)
        except InstrumentNotRegistered:
            self._respond(403, {"error": "instrument is not registered to this node"})
            return
        except (InvalidStreamUnit, UnknownStream) as error:
            self._respond(422, {"error": str(error)})
            return
        except RecordIdentityConflict as error:
            self._respond(409, {"error": str(error)})
            return
        except PlatformError:
            logging.exception("Failed to store remote observations")
            self._respond(503, {"error": "observation storage failed"})
            return

        self._respond(202, {"stored": stored})

    def _enroll(self) -> None:
        pairing_token = self.server.pairing_token
        if pairing_token is None:
            self._respond(503, {"error": "node pairing is disabled"})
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
            node_id, instruments = _parse_enrollment(payload)
        except (KeyError, TypeError, ValueError):
            self._respond(400, {"error": "invalid enrollment payload"})
            return

        credential = secrets.token_urlsafe(32)
        try:
            registered_instruments = self.server.recorder.enroll_remote_node(
                node_id, instruments, credential
            )
        except (InvalidNodeId, InvalidInstrumentId, InvalidInstrumentKey) as error:
            self._respond(400, {"error": str(error)})
            return
        except UnknownInstrumentType as error:
            self._respond(422, {"error": str(error)})
            return
        except (
            NodeRegistrationConflict,
            InstrumentRegistrationConflict,
            StreamDefinitionConflict,
        ) as error:
            self._respond(409, {"error": str(error)})
            return
        except PlatformError:
            logging.exception("Failed to register a remote node")
            self._respond(503, {"error": "node registration failed"})
            return

        self._respond(
            201,
            {
                "node_id": node_id,
                "credential": credential,
                "instruments": [
                    {"instrument_key": instrument_key, "instrument_id": instrument_id}
                    for instrument_key, instrument_id in registered_instruments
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

    def _authenticated_node_id(self) -> str | None:
        token = self._bearer_token()
        if token is None:
            return None
        return self.server.recorder.authenticate_node(token)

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
        logging.info("Remote node HTTP request: %s", format_string % args)


def _parse_enrollment(payload: dict[str, object]) -> tuple[str, list[tuple[str, str]]]:
    if set(payload) != {"node_id", "instruments"}:
        raise ValueError("enrollment requires only node_id and instruments")
    node_id = payload["node_id"]
    instrument_entries = payload["instruments"]
    if not isinstance(node_id, str) or not 1 <= len(node_id) <= 128:
        raise ValueError("node_id must be a non-empty string of at most 128 characters")
    if node_id != node_id.strip():
        raise ValueError("node_id must not have surrounding whitespace")
    if (
        not isinstance(instrument_entries, list)
        or not 1 <= len(instrument_entries) <= MAX_INSTRUMENTS_PER_NODE
    ):
        raise ValueError("instruments must be a non-empty bounded array")

    instruments: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    for entry in instrument_entries:
        if not isinstance(entry, dict) or set(entry) != {"instrument_key", "instrument_type"}:
            raise ValueError("each instrument requires only instrument_key and instrument_type")
        instrument_key = entry["instrument_key"]
        instrument_type = entry["instrument_type"]
        if not isinstance(instrument_key, str) or not 1 <= len(instrument_key) <= 128:
            raise ValueError("instrument_key must be a non-empty string of at most 128 characters")
        if instrument_key != instrument_key.strip():
            raise ValueError("instrument_key must not have surrounding whitespace")
        if not isinstance(instrument_type, str) or not 1 <= len(instrument_type) <= 64:
            raise ValueError("instrument_type must be a non-empty string of at most 64 characters")
        if instrument_key in seen_keys:
            raise ValueError("instrument_key values must be unique within a node")
        seen_keys.add(instrument_key)
        instruments.append((instrument_key, instrument_type))
    return node_id, instruments


def _parse_instrument_observations(
    payload: dict[str, object],
) -> list[tuple[str, list[dict[str, object]]]]:
    if set(payload) != {"instruments"}:
        raise ValueError("payload must contain only instruments")
    instrument_entries = payload["instruments"]
    if (
        not isinstance(instrument_entries, list)
        or not 1 <= len(instrument_entries) <= MAX_INSTRUMENTS_PER_NODE
    ):
        raise ValueError("instruments must be a non-empty bounded array")

    instruments: list[tuple[str, list[dict[str, object]]]] = []
    seen_instruments: set[str] = set()
    observation_count = 0
    for entry in instrument_entries:
        if not isinstance(entry, dict) or set(entry) != {"instrument_id", "observations"}:
            raise ValueError("each instrument requires only instrument_id and observations")
        instrument_id = entry["instrument_id"]
        observations = entry["observations"]
        if not isinstance(instrument_id, str) or not 1 <= len(instrument_id) <= 128:
            raise ValueError("instrument_id must be a non-empty string of at most 128 characters")
        if instrument_id != instrument_id.strip() or instrument_id in seen_instruments:
            raise ValueError("instrument_id must be unique and have no surrounding whitespace")
        if not isinstance(observations, list) or not observations:
            raise ValueError("each instrument must contain at least one observation")
        seen_instruments.add(instrument_id)
        records: list[dict[str, object]] = []
        for observation in observations:
            if not isinstance(observation, dict):
                raise ValueError("observations must be objects")
            records.append(observation)
            observation_count += 1
            if observation_count > MAX_OBSERVATIONS_PER_REQUEST:
                raise ValueError("too many observations in request")
        instruments.append((instrument_id, records))
    return instruments
