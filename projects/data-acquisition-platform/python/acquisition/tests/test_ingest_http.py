import hashlib
import json
import sqlite3
import threading
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from data_acquisition.acquisition.errors import InvalidInstrumentConfiguration
from data_acquisition.acquisition.ingest.http import (
    MAX_BODY_BYTES,
    PAIRING_TOKEN_ENV,
    RemoteIngestHTTPServer,
    load_pairing_token,
)
from data_acquisition.acquisition.catalog import RELATIVE_HUMIDITY, TEMPERATURE, WIND_SPEED
from data_acquisition.acquisition.recording import RecordingService
from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter

PAIRING_TOKEN = "pairing-secret-" + "p" * 40
OBSERVATION_TIME = "2026-11-30T12:00:00Z"


class RemoteIngestHTTPServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "observations.sqlite3"
        self.database_path = path
        recorder = RecordingService(SQLiteRecordWriter(path))
        self.reader = SQLiteRecordReader(path)
        self.writer = SQLiteRecordWriter(path)
        self.server = RemoteIngestHTTPServer(("127.0.0.1", 0), recorder, PAIRING_TOKEN)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _post(
        self,
        path: str,
        document: dict[str, object],
        token: str,
    ) -> tuple[int, dict[str, object]]:
        request = Request(
            self.base_url + path,
            data=json.dumps(document).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            response = urlopen(request, timeout=2)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read())

    def _pair(
        self,
        node_id: str = "esp32-node-01",
        instruments: list[dict[str, str]] | None = None,
    ) -> tuple[str, dict[str, str]]:
        manifest = instruments or [
            {"instrument_key": "temp-humidity", "instrument_type": "temperature_humidity"}
        ]
        status, response = self._post(
            "/v1/enroll",
            {"node_id": node_id, "instruments": manifest},
            PAIRING_TOKEN,
        )
        self.assertEqual(status, 201)
        self.assertEqual(response["node_id"], node_id)
        registered = {
            entry["instrument_key"]: entry["instrument_id"] for entry in response["instruments"]
        }
        return str(response["credential"]), registered

    @staticmethod
    def _record(
        observation_id: str,
        name: str,
        unit: str,
        value: float,
        observed_at: str = OBSERVATION_TIME,
    ) -> dict[str, object]:
        return {
            "id": observation_id,
            "observed_at": observed_at,
            "n": name,
            "u": unit,
            "v": value,
        }

    @staticmethod
    def _payload(
        instrument_id: str, observations: list[dict[str, object]]
    ) -> dict[str, object]:
        return {
            "instruments": [
                {"instrument_id": instrument_id, "observations": observations}
            ]
        }

    def test_pairing_assigns_instrument_ids_and_accepts_multiple_instrument_types(self) -> None:
        credential, instrument_ids = self._pair(
            instruments=[
                {"instrument_key": "temp-humidity", "instrument_type": "temperature_humidity"},
                {"instrument_key": "second-temp-humidity", "instrument_type": "temperature_humidity"},
                {"instrument_key": "wind", "instrument_type": "wind"},
            ]
        )
        self.assertEqual(
            set(instrument_ids),
            {"temp-humidity", "second-temp-humidity", "wind"},
        )
        self.assertEqual(len(set(instrument_ids.values())), 3)
        with closing(sqlite3.connect(self.database_path)) as connection:
            device = connection.execute(
                "SELECT credential_hash FROM nodes WHERE node_id = ?",
                ("esp32-node-01",),
            ).fetchone()
        self.assertEqual(device[0], hashlib.sha256(credential.encode("utf-8")).hexdigest())
        self.assertNotEqual(device[0], credential)

        payload = {
            "instruments": [
                {
                    "instrument_id": instrument_ids["temp-humidity"],
                    "observations": [
                        self._record(
                            "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
                            "air-temperature",
                            "Cel",
                            21.5,
                        ),
                        self._record(
                            "064c253e-fca2-4c5c-90d8-6f7a43d451b2",
                            "relative-humidity",
                            "%RH",
                            48.2,
                        ),
                    ],
                },
                {
                    "instrument_id": instrument_ids["wind"],
                    "observations": [
                        self._record(
                            "064c253e-fca2-4c5c-90d8-6f7a43d451b3",
                            "wind-speed",
                            "m/s",
                            12.4,
                        )
                    ],
                },
                {
                    "instrument_id": instrument_ids["second-temp-humidity"],
                    "observations": [
                        self._record(
                            "064c253e-fca2-4c5c-90d8-6f7a43d451b4",
                            "air-temperature",
                            "Cel",
                            18.3,
                        )
                    ],
                },
            ]
        }
        status, response = self._post("/v1/observations", payload, credential)

        self.assertEqual((status, response), (202, {"stored": 4}))
        stored = {
            (item.instrument_id, item.stream_key): item
            for item in self.reader.recent_observations(limit=20)
        }
        self.assertAlmostEqual(
            stored[(instrument_ids["temp-humidity"], TEMPERATURE.key)].value,
            294.65,
        )
        self.assertAlmostEqual(
            stored[(instrument_ids["temp-humidity"], RELATIVE_HUMIDITY.key)].value,
            0.482,
        )
        self.assertEqual(
            stored[(instrument_ids["wind"], WIND_SPEED.key)].instrument_id,
            instrument_ids["wind"],
        )
        self.assertAlmostEqual(
            stored[(instrument_ids["second-temp-humidity"], TEMPERATURE.key)].value,
            291.45,
        )

    def test_pairing_rejects_an_invalid_secret_without_registering_the_device(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {
                "node_id": "foreign-device",
                "instruments": [{"instrument_key": "th", "instrument_type": "temperature_humidity"}],
            },
            "wrong-pairing-secret",
        )

        self.assertEqual(status, 401)
        self.assertEqual(self.writer.list_remote_nodes(), [])

    def test_pairing_rejects_unknown_instrument_types(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {
                "node_id": "esp32-node-01",
                "instruments": [{"instrument_key": "th", "instrument_type": "unknown"}],
            },
            PAIRING_TOKEN,
        )

        self.assertEqual(status, 422)
        self.assertEqual(self.writer.list_remote_nodes(), [])

    def test_pairing_rejects_duplicate_instrument_keys(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {
                "node_id": "esp32-node-01",
                "instruments": [
                    {"instrument_key": "same", "instrument_type": "wind"},
                    {"instrument_key": "same", "instrument_type": "wind"},
                ],
            },
            PAIRING_TOKEN,
        )

        self.assertEqual(status, 400)
        self.assertEqual(self.writer.list_remote_nodes(), [])

    def test_pairing_rejects_reserved_local_node_id(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {
                "node_id": "local:forged",
                "instruments": [{"instrument_key": "wind", "instrument_type": "wind"}],
            },
            PAIRING_TOKEN,
        )

        self.assertEqual(status, 400)
        self.assertEqual(self.writer.list_remote_nodes(), [])

    def test_repairing_rotates_credentials_and_preserves_instrument_ids(self) -> None:
        old_credential, old_sensors = self._pair()
        new_credential, new_sensors = self._pair()

        old_status, _ = self._post(
            "/v1/observations",
            self._payload(
                old_sensors["temp-humidity"],
                [
                    self._record(
                        "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
                        "air-temperature",
                        "Cel",
                        21.5,
                    )
                ],
            ),
            old_credential,
        )
        new_status, _ = self._post(
            "/v1/observations",
            self._payload(
                new_sensors["temp-humidity"],
                [
                    self._record(
                        "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
                        "air-temperature",
                        "Cel",
                        21.5,
                    )
                ],
            ),
            new_credential,
        )

        self.assertNotEqual(old_credential, new_credential)
        self.assertEqual(old_sensors, new_sensors)
        self.assertEqual(old_status, 401)
        self.assertEqual(new_status, 202)

    def test_unknown_credentials_cannot_submit_readings(self) -> None:
        _, instrument_ids = self._pair()
        status, _ = self._post(
            "/v1/observations",
            self._payload(
                instrument_ids["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
            ),
            "unrecognized-device-secret",
        )

        self.assertEqual(status, 401)
        self.assertEqual(self.reader.recent_observations(), [])

    def test_device_cannot_submit_readings_for_another_devices_sensor(self) -> None:
        credential_a, _ = self._pair("esp32-a")
        _, instrument_ids_b = self._pair("esp32-b")
        status, _ = self._post(
            "/v1/observations",
            self._payload(
                instrument_ids_b["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
            ),
            credential_a,
        )

        self.assertEqual(status, 403)
        self.assertEqual(self.reader.recent_observations(), [])

    def test_retrying_observations_is_idempotent(self) -> None:
        credential, instrument_ids = self._pair()
        payload = self._payload(
            instrument_ids["temp-humidity"],
            [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
        )

        first = self._post("/v1/observations", payload, credential)
        second = self._post("/v1/observations", payload, credential)

        self.assertEqual(first, (202, {"stored": 1}))
        self.assertEqual(second, (202, {"stored": 0}))
        self.assertEqual(len(self.reader.recent_observations()), 1)

    def test_reusing_an_id_for_different_data_is_rejected(self) -> None:
        credential, instrument_ids = self._pair()
        self._post(
            "/v1/observations",
            self._payload(
                instrument_ids["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
            ),
            credential,
        )

        status, _ = self._post(
            "/v1/observations",
            self._payload(
                instrument_ids["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 22.0)],
            ),
            credential,
        )

        self.assertEqual(status, 409)
        self.assertAlmostEqual(self.reader.recent_observations()[0].value, 294.65)

    def test_rejects_units_that_do_not_match_the_property(self) -> None:
        credential, instrument_ids = self._pair()
        status, _ = self._post(
            "/v1/observations",
            self._payload(
                instrument_ids["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "%RH", 21.5)],
            ),
            credential,
        )

        self.assertEqual(status, 422)
        self.assertEqual(self.reader.recent_observations(), [])

    def test_rejects_a_client_supplied_node_id_in_telemetry(self) -> None:
        credential, instrument_ids = self._pair()
        payload = self._payload(
            instrument_ids["temp-humidity"],
            [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
        )
        payload["node_id"] = "another-node"

        status, _ = self._post("/v1/observations", payload, credential)

        self.assertEqual(status, 400)
        self.assertEqual(self.reader.recent_observations(), [])

    def test_rejects_a_body_larger_than_the_limit(self) -> None:
        credential, instrument_ids = self._pair()
        payload = self._payload(
            instrument_ids["temp-humidity"],
            [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
        )
        payload["padding"] = "x" * MAX_BODY_BYTES

        status, _ = self._post("/v1/observations", payload, credential)

        self.assertEqual(status, 413)
        self.assertEqual(self.reader.recent_observations(), [])


class PairingTokenTests(unittest.TestCase):
    def test_pairing_token_is_optional_but_must_be_long_when_configured(self) -> None:
        self.assertIsNone(load_pairing_token({}))
        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "at least 32 characters"):
            load_pairing_token({PAIRING_TOKEN_ENV: "short"})
        self.assertEqual(
            load_pairing_token({PAIRING_TOKEN_ENV: PAIRING_TOKEN}),
            PAIRING_TOKEN,
        )
        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "surrounding whitespace"):
            load_pairing_token({PAIRING_TOKEN_ENV: " " + PAIRING_TOKEN})


if __name__ == "__main__":
    unittest.main()
