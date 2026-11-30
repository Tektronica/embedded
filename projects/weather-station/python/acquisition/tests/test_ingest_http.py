import json
import hashlib
import sqlite3
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from weather_station.acquisition.ingest.http import (
    MAX_BODY_BYTES,
    PAIRING_TOKEN_ENV,
    RemotePushHTTPServer,
    load_pairing_token,
)
from weather_station.acquisition.recording import RecordingService
from weather_station.shared.db.sqlite_reader import SQLiteMeasurementReader
from weather_station.shared.db.sqlite_writer import SQLiteMeasurementWriter
from weather_station.shared.registry import TEMPERATURE
from weather_station.acquisition.errors import InvalidSensorConfiguration


PAIRING_TOKEN = "pairing-secret-" + "p" * 40


class RemotePushHTTPServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "readings.sqlite3"
        self.database_path = path
        recorder = RecordingService(SQLiteMeasurementWriter(path))
        self.reader = SQLiteMeasurementReader(path)
        self.server = RemotePushHTTPServer(
            ("127.0.0.1", 0), recorder, PAIRING_TOKEN
        )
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
        self, sensor_id: str = "sensor-esp32", sensor_type: str = "temperature_humidity"
    ) -> str:
        status, response = self._post(
            "/v1/enroll",
            {"sensor_id": sensor_id, "sensor_type": sensor_type},
            PAIRING_TOKEN,
        )
        self.assertEqual(status, 201)
        self.assertEqual(response["sensor_id"], sensor_id)
        return str(response["credential"])

    def _payload(self, *, unit: str = TEMPERATURE.si_unit, value: float = 294.65) -> dict[str, object]:
        return {
            "measurements": [
                {
                    "id": "064c253e-fca2-4c5c-90d8-6f7a43d451b1",
                    "observed_at": "2026-11-30T12:00:00Z",
                    "property_id": TEMPERATURE.property_id,
                    "value": value,
                    "unit": unit,
                }
            ]
        }

    def test_pairing_registers_a_sensor_and_issues_a_device_credential(self) -> None:
        credential = self._pair()

        self.assertEqual(
            self.reader.registered_sensors(),
            [("sensor-esp32", "temperature_humidity")],
        )
        with sqlite3.connect(self.database_path) as connection:
            stored_hash = connection.execute(
                "SELECT credential_hash FROM remote_sensor_credentials WHERE sensor_id = ?",
                ("sensor-esp32",),
            ).fetchone()[0]
        self.assertEqual(stored_hash, hashlib.sha256(credential.encode("utf-8")).hexdigest())
        self.assertNotEqual(stored_hash, credential)

        status, response = self._post("/v1/readings", self._payload(), credential)

        self.assertEqual(status, 202)
        self.assertEqual(response, {"stored": 1})
        stored = self.reader.latest()
        self.assertEqual(stored[0].measurement.sensor_id, "sensor-esp32")
        self.assertEqual(stored[0].measurement.value, 294.65)

    def test_pairing_rejects_an_invalid_secret_without_registering_the_sensor(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {"sensor_id": "sensor-foreign", "sensor_type": "temperature_humidity"},
            "wrong-pairing-secret",
        )

        self.assertEqual(status, 401)
        self.assertEqual(self.reader.registered_sensors(), [])

    def test_pairing_rejects_unknown_sensor_types(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {"sensor_id": "sensor-esp32", "sensor_type": "unknown"},
            PAIRING_TOKEN,
        )

        self.assertEqual(status, 422)
        self.assertEqual(self.reader.registered_sensors(), [])

    def test_pairing_cannot_claim_a_locally_registered_sensor(self) -> None:
        self.server.recorder.register_sensor("sensor-am2302", "temperature_humidity")

        status, _ = self._post(
            "/v1/enroll",
            {"sensor_id": "sensor-am2302", "sensor_type": "temperature_humidity"},
            PAIRING_TOKEN,
        )

        self.assertEqual(status, 409)

    def test_repairing_replaces_the_device_credential(self) -> None:
        old_credential = self._pair()
        new_credential = self._pair()

        old_status, _ = self._post("/v1/readings", self._payload(), old_credential)
        new_status, _ = self._post("/v1/readings", self._payload(), new_credential)

        self.assertNotEqual(old_credential, new_credential)
        self.assertEqual(old_status, 401)
        self.assertEqual(new_status, 202)

    def test_unknown_credentials_cannot_submit_readings(self) -> None:
        status, _ = self._post("/v1/readings", self._payload(), "unrecognized-device-secret")

        self.assertEqual(status, 401)
        self.assertEqual(self.reader.latest(), [])

    def test_retrying_the_same_measurement_is_idempotent(self) -> None:
        credential = self._pair()
        first_status, first_response = self._post("/v1/readings", self._payload(), credential)
        second_status, second_response = self._post("/v1/readings", self._payload(), credential)

        self.assertEqual((first_status, first_response), (202, {"stored": 1}))
        self.assertEqual((second_status, second_response), (202, {"stored": 0}))
        self.assertEqual(len(self.reader.latest()), 1)

    def test_reusing_an_id_for_different_data_is_rejected(self) -> None:
        credential = self._pair()
        self._post("/v1/readings", self._payload(), credential)

        status, _ = self._post(
            "/v1/readings", self._payload(value=300.0), credential
        )

        self.assertEqual(status, 409)
        self.assertEqual(self.reader.latest()[0].measurement.value, 294.65)

    def test_rejects_an_invalid_unit_without_writing(self) -> None:
        credential = self._pair()

        status, _ = self._post(
            "/v1/readings", self._payload(unit="degrees"), credential
        )

        self.assertEqual(status, 422)
        self.assertEqual(self.reader.latest(), [])

    def test_payload_cannot_choose_another_sensor_identity(self) -> None:
        credential = self._pair()
        payload = self._payload()
        payload["sensor_id"] = "sensor-am2302"

        status, _ = self._post("/v1/readings", payload, credential)

        self.assertEqual(status, 400)
        self.assertEqual(self.reader.latest(), [])

    def test_rejects_a_body_larger_than_the_limit(self) -> None:
        credential = self._pair()
        payload = self._payload()
        payload["padding"] = "x" * MAX_BODY_BYTES

        status, _ = self._post("/v1/readings", payload, credential)

        self.assertEqual(status, 413)
        self.assertEqual(self.reader.latest(), [])


class PairingTokenTests(unittest.TestCase):
    def test_pairing_token_is_optional_but_must_be_long_when_configured(self) -> None:
        self.assertIsNone(load_pairing_token({}))
        with self.assertRaisesRegex(InvalidSensorConfiguration, "at least 32 characters"):
            load_pairing_token({PAIRING_TOKEN_ENV: "short"})
        self.assertEqual(
            load_pairing_token({PAIRING_TOKEN_ENV: PAIRING_TOKEN}),
            PAIRING_TOKEN,
        )
        with self.assertRaisesRegex(InvalidSensorConfiguration, "surrounding whitespace"):
            load_pairing_token({PAIRING_TOKEN_ENV: " " + PAIRING_TOKEN})


if __name__ == "__main__":
    unittest.main()
