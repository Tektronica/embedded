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

from data_acquisition.acquisition.errors import InvalidSensorConfiguration
from data_acquisition.acquisition.ingest.http import (
    MAX_BODY_BYTES,
    PAIRING_TOKEN_ENV,
    RemotePushHTTPServer,
    load_pairing_token,
)
from data_acquisition.acquisition.recording import RecordingService
from data_acquisition.shared.db.sqlite_reader import SQLiteMeasurementReader
from data_acquisition.shared.db.sqlite_writer import SQLiteMeasurementWriter
from data_acquisition.shared.registry import RELATIVE_HUMIDITY, TEMPERATURE, WIND_SPEED

PAIRING_TOKEN = "pairing-secret-" + "p" * 40
OBSERVATION_TIME = "2026-11-30T12:00:00Z"


class RemotePushHTTPServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "readings.sqlite3"
        self.database_path = path
        recorder = RecordingService(SQLiteMeasurementWriter(path))
        self.reader = SQLiteMeasurementReader(path)
        self.writer = SQLiteMeasurementWriter(path)
        self.server = RemotePushHTTPServer(("127.0.0.1", 0), recorder, PAIRING_TOKEN)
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
        device_id: str = "esp32-node-01",
        sensors: list[dict[str, str]] | None = None,
    ) -> tuple[str, dict[str, str]]:
        manifest = sensors or [
            {"sensor_key": "temp-humidity", "sensor_type": "temperature_humidity"}
        ]
        status, response = self._post(
            "/v1/enroll",
            {"device_id": device_id, "sensors": manifest},
            PAIRING_TOKEN,
        )
        self.assertEqual(status, 201)
        self.assertEqual(response["device_id"], device_id)
        registered = {
            entry["sensor_key"]: entry["sensor_id"] for entry in response["sensors"]
        }
        return str(response["credential"]), registered

    @staticmethod
    def _record(
        measurement_id: str,
        name: str,
        unit: str,
        value: float,
        observed_at: str = OBSERVATION_TIME,
    ) -> dict[str, object]:
        return {
            "id": measurement_id,
            "observed_at": observed_at,
            "n": name,
            "u": unit,
            "v": value,
        }

    @staticmethod
    def _payload(sensor_id: str, measurements: list[dict[str, object]]) -> dict[str, object]:
        return {"sensors": [{"sensor_id": sensor_id, "measurements": measurements}]}

    def test_pairing_assigns_sensor_ids_and_accepts_multiple_sensor_types(self) -> None:
        credential, sensor_ids = self._pair(
            sensors=[
                {"sensor_key": "temp-humidity", "sensor_type": "temperature_humidity"},
                {"sensor_key": "second-temp-humidity", "sensor_type": "temperature_humidity"},
                {"sensor_key": "wind", "sensor_type": "wind"},
            ]
        )
        self.assertEqual(
            set(sensor_ids),
            {"temp-humidity", "second-temp-humidity", "wind"},
        )
        self.assertEqual(len(set(sensor_ids.values())), 3)
        with closing(sqlite3.connect(self.database_path)) as connection:
            device = connection.execute(
                "SELECT credential_hash FROM devices WHERE device_id = ?",
                ("esp32-node-01",),
            ).fetchone()
        self.assertEqual(device[0], hashlib.sha256(credential.encode("utf-8")).hexdigest())
        self.assertNotEqual(device[0], credential)

        payload = {
            "sensors": [
                {
                    "sensor_id": sensor_ids["temp-humidity"],
                    "measurements": [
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
                    "sensor_id": sensor_ids["wind"],
                    "measurements": [
                        self._record(
                            "064c253e-fca2-4c5c-90d8-6f7a43d451b3",
                            "wind-speed",
                            "m/s",
                            12.4,
                        )
                    ],
                },
                {
                    "sensor_id": sensor_ids["second-temp-humidity"],
                    "measurements": [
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
        status, response = self._post("/v1/readings", payload, credential)

        self.assertEqual((status, response), (202, {"stored": 4}))
        stored = {
            (item.measurement.sensor_id, item.measurement.property_id): item.measurement
            for item in self.reader.latest()
        }
        self.assertAlmostEqual(
            stored[(sensor_ids["temp-humidity"], TEMPERATURE.property_id)].value,
            294.65,
        )
        self.assertAlmostEqual(
            stored[(sensor_ids["temp-humidity"], RELATIVE_HUMIDITY.property_id)].value,
            0.482,
        )
        self.assertEqual(
            stored[(sensor_ids["wind"], WIND_SPEED.property_id)].sensor_id,
            sensor_ids["wind"],
        )
        self.assertAlmostEqual(
            stored[(sensor_ids["second-temp-humidity"], TEMPERATURE.property_id)].value,
            291.45,
        )

    def test_pairing_rejects_an_invalid_secret_without_registering_the_device(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {
                "device_id": "foreign-device",
                "sensors": [{"sensor_key": "th", "sensor_type": "temperature_humidity"}],
            },
            "wrong-pairing-secret",
        )

        self.assertEqual(status, 401)
        self.assertEqual(self.writer.list_remote_devices(), [])

    def test_pairing_rejects_unknown_sensor_types(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {
                "device_id": "esp32-node-01",
                "sensors": [{"sensor_key": "th", "sensor_type": "unknown"}],
            },
            PAIRING_TOKEN,
        )

        self.assertEqual(status, 422)
        self.assertEqual(self.writer.list_remote_devices(), [])

    def test_pairing_rejects_duplicate_sensor_keys(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {
                "device_id": "esp32-node-01",
                "sensors": [
                    {"sensor_key": "same", "sensor_type": "wind"},
                    {"sensor_key": "same", "sensor_type": "wind"},
                ],
            },
            PAIRING_TOKEN,
        )

        self.assertEqual(status, 400)
        self.assertEqual(self.writer.list_remote_devices(), [])

    def test_pairing_rejects_reserved_local_device_id(self) -> None:
        status, _ = self._post(
            "/v1/enroll",
            {
                "device_id": "local:forged",
                "sensors": [{"sensor_key": "wind", "sensor_type": "wind"}],
            },
            PAIRING_TOKEN,
        )

        self.assertEqual(status, 400)
        self.assertEqual(self.writer.list_remote_devices(), [])

    def test_repairing_rotates_credentials_and_preserves_sensor_ids(self) -> None:
        old_credential, old_sensors = self._pair()
        new_credential, new_sensors = self._pair()

        old_status, _ = self._post(
            "/v1/readings",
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
            "/v1/readings",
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
        _, sensor_ids = self._pair()
        status, _ = self._post(
            "/v1/readings",
            self._payload(
                sensor_ids["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
            ),
            "unrecognized-device-secret",
        )

        self.assertEqual(status, 401)
        self.assertEqual(self.reader.latest(), [])

    def test_device_cannot_submit_readings_for_another_devices_sensor(self) -> None:
        credential_a, _ = self._pair("esp32-a")
        _, sensor_ids_b = self._pair("esp32-b")
        status, _ = self._post(
            "/v1/readings",
            self._payload(
                sensor_ids_b["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
            ),
            credential_a,
        )

        self.assertEqual(status, 403)
        self.assertEqual(self.reader.latest(), [])

    def test_retrying_measurements_is_idempotent(self) -> None:
        credential, sensor_ids = self._pair()
        payload = self._payload(
            sensor_ids["temp-humidity"],
            [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
        )

        first = self._post("/v1/readings", payload, credential)
        second = self._post("/v1/readings", payload, credential)

        self.assertEqual(first, (202, {"stored": 1}))
        self.assertEqual(second, (202, {"stored": 0}))
        self.assertEqual(len(self.reader.latest()), 1)

    def test_reusing_an_id_for_different_data_is_rejected(self) -> None:
        credential, sensor_ids = self._pair()
        self._post(
            "/v1/readings",
            self._payload(
                sensor_ids["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
            ),
            credential,
        )

        status, _ = self._post(
            "/v1/readings",
            self._payload(
                sensor_ids["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 22.0)],
            ),
            credential,
        )

        self.assertEqual(status, 409)
        self.assertAlmostEqual(self.reader.latest()[0].measurement.value, 294.65)

    def test_rejects_units_that_do_not_match_the_property(self) -> None:
        credential, sensor_ids = self._pair()
        status, _ = self._post(
            "/v1/readings",
            self._payload(
                sensor_ids["temp-humidity"],
                [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "%RH", 21.5)],
            ),
            credential,
        )

        self.assertEqual(status, 422)
        self.assertEqual(self.reader.latest(), [])

    def test_rejects_a_client_supplied_device_id_in_telemetry(self) -> None:
        credential, sensor_ids = self._pair()
        payload = self._payload(
            sensor_ids["temp-humidity"],
            [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
        )
        payload["device_id"] = "another-device"

        status, _ = self._post("/v1/readings", payload, credential)

        self.assertEqual(status, 400)
        self.assertEqual(self.reader.latest(), [])

    def test_rejects_a_body_larger_than_the_limit(self) -> None:
        credential, sensor_ids = self._pair()
        payload = self._payload(
            sensor_ids["temp-humidity"],
            [self._record("064c253e-fca2-4c5c-90d8-6f7a43d451b1", "air-temperature", "Cel", 21.5)],
        )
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
