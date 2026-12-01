import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from data_acquisition.acquisition.config import (
    LocalSensorConfig,
    parse_sensor_configs,
)
from data_acquisition.acquisition.errors import (
    InvalidAcquisitionConfiguration,
    InvalidIngestionConfiguration,
    InvalidSensorConfiguration,
)
from data_acquisition.acquisition.sources.local.detection import SensorDetector
from data_acquisition.acquisition.sources.local.factory import DEFAULT_BUILDERS, SensorFactory
from data_acquisition.acquisition.settings import AcquisitionSettings
from data_acquisition.shared.measurements import Measurement


class StubSensor:
    sensor_type = "temperature_humidity"

    def __init__(self, sensor_id: str, readable: bool) -> None:
        self.sensor_id = sensor_id
        self.readable = readable
        self.closed = False

    def read(self) -> list[Measurement]:
        if not self.readable:
            raise RuntimeError("no response on GPIO 4")
        return []

    def close(self) -> None:
        self.closed = True


class SensorDetectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.built: list[StubSensor] = []

        def present(sensor_id: str, options: dict[str, Any], factory: SensorFactory) -> StubSensor:
            sensor = StubSensor(sensor_id, readable=True)
            self.built.append(sensor)
            return sensor

        def unplugged(sensor_id: str, options: dict[str, Any], factory: SensorFactory) -> StubSensor:
            sensor = StubSensor(sensor_id, readable=False)
            self.built.append(sensor)
            return sensor

        def missing_bus(sensor_id: str, options: dict[str, Any], factory: SensorFactory) -> StubSensor:
            raise OSError("No I2C device at address: 0x76")

        self.factory = SensorFactory({"present": present, "unplugged": unplugged, "missing-bus": missing_bus})

    def test_keeps_only_sensors_that_answer(self) -> None:
        configs = [
            LocalSensorConfig("a", "present"),
            LocalSensorConfig("b", "unplugged"),
            LocalSensorConfig("c", "missing-bus"),
        ]

        detected = SensorDetector(self.factory).detect(configs)

        self.assertEqual([item.sensor.sensor_id for item in detected], ["a"])
        self.assertTrue(self.built[1].closed)

    def test_keeps_location_and_name_metadata_with_detected_sensor(self) -> None:
        config = LocalSensorConfig(
            "ambient-outdoor-01",
            "present",
            location_id="outdoor",
            display_name="Outdoor ambient",
        )

        detected = SensorDetector(self.factory).detect([config])

        self.assertEqual(detected[0].location_id, "outdoor")
        self.assertEqual(detected[0].display_name, "Outdoor ambient")

    def test_unknown_model_is_a_configuration_error(self) -> None:
        with self.assertRaises(InvalidSensorConfiguration):
            SensorDetector(self.factory).detect([LocalSensorConfig("a", "made-up")])

    def test_invalid_option_value_is_not_treated_as_missing_hardware(self) -> None:
        with self.assertRaises(InvalidSensorConfiguration):
            SensorDetector(SensorFactory()).detect(
                [LocalSensorConfig("sensor-am2302", "am2302", {"gpio": "four"})]
            )


class SensorFactoryTests(unittest.TestCase):
    def test_am2302_configured_gpio_is_passed_to_the_adapter(self) -> None:
        config = LocalSensorConfig("sensor-am2302", "am2302", {"gpio": 4})

        with patch("data_acquisition.acquisition.sources.local.adapters.am2302.AM2302Sensor") as adapter:
            SensorFactory().build(config)

        adapter.assert_called_once_with(sensor_id="sensor-am2302", gpio_pin=4)

    def test_every_documented_model_has_a_builder(self) -> None:
        self.assertEqual(
            set(DEFAULT_BUILDERS),
            {"am2302", "bme280", "sgp30", "veml6075", "bh1750", "ds18b20", "as3935",
             "anemometer", "rain-gauge", "wind-vane", "soil-moisture"},
        )

    def test_unknown_option_is_rejected_before_touching_hardware(self) -> None:
        with self.assertRaisesRegex(InvalidSensorConfiguration, "unknown options: pin"):
            SensorFactory().build(LocalSensorConfig("sensor-am2302", "am2302", {"pin": 4}))

    def test_wrong_option_type_and_range_are_configuration_errors(self) -> None:
        for options in ({"gpio": "four"}, {"gpio": 40}):
            with self.subTest(options=options):
                with self.assertRaises(InvalidSensorConfiguration):
                    SensorFactory().build(LocalSensorConfig("sensor-am2302", "am2302", options))

    def test_nonfinite_calibration_is_a_configuration_error(self) -> None:
        with self.assertRaisesRegex(InvalidSensorConfiguration, "must be finite"):
            SensorFactory().build(
                LocalSensorConfig("wind", "anemometer", {"meters_per_second_per_hz": float("nan")})
            )


class SensorConfigTests(unittest.TestCase):
    def test_parses_devices_with_model_options(self) -> None:
        configs = parse_sensor_configs(
            [
                {
                    "id": "ambient-outdoor-01",
                    "model": "am2302",
                    "gpio": 4,
                    "location_id": "outdoor",
                    "name": "Outdoor ambient",
                },
                {"id": "sensor-bme280", "model": "bme280", "i2c_address": 119},
            ]
        )

        self.assertEqual(
            configs[0],
            LocalSensorConfig(
                "ambient-outdoor-01", "am2302", {"gpio": 4}, "outdoor", "Outdoor ambient"
            ),
        )
        self.assertEqual(configs[1].options, {"i2c_address": 0x77})

    def test_duplicate_ids_are_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidSensorConfiguration, "unique"):
            parse_sensor_configs(
                [{"id": "a", "model": "am2302"}, {"id": "a", "model": "bme280"}]
            )

    def test_devices_must_be_an_array(self) -> None:
        with self.assertRaisesRegex(InvalidSensorConfiguration, "array of objects"):
            parse_sensor_configs("not an array")

    def test_each_device_must_be_an_object(self) -> None:
        with self.assertRaisesRegex(InvalidSensorConfiguration, "JSON object"):
            parse_sensor_configs(["am2302"])

    def test_id_must_be_a_non_empty_trimmed_string(self) -> None:
        for sensor_id in ("", " sensor-am2302", 7, None):
            with self.subTest(sensor_id=sensor_id):
                with self.assertRaisesRegex(InvalidSensorConfiguration, "non-empty id"):
                    parse_sensor_configs([{"id": sensor_id, "model": "am2302"}])

    def test_model_must_be_a_string(self) -> None:
        with self.assertRaisesRegex(InvalidSensorConfiguration, "needs a model"):
            parse_sensor_configs([{"id": "sensor-am2302", "model": 4}])

    def test_location_id_must_be_a_non_empty_trimmed_string(self) -> None:
        for location_id in ("", " outdoors", 4):
            with self.subTest(location_id=location_id):
                with self.assertRaisesRegex(InvalidSensorConfiguration, "location_id"):
                    parse_sensor_configs(
                        [{"id": "ambient-01", "model": "am2302", "location_id": location_id}]
                    )

    def test_name_must_be_a_non_empty_trimmed_string(self) -> None:
        for name in ("", " ambient", 4):
            with self.subTest(name=name), self.assertRaisesRegex(
                InvalidSensorConfiguration, "name"
            ):
                parse_sensor_configs([{"id": "ambient-01", "model": "am2302", "name": name}])

    def test_remote_sensors_cannot_be_manually_configured(self) -> None:
        with self.assertRaisesRegex(InvalidSensorConfiguration, "paired at runtime"):
            parse_sensor_configs(
                [
                    {
                        "id": "sensor-esp32",
                        "source": "http-push",
                        "sensor_type": "temperature_humidity",
                    }
                ]
            )

    def test_empty_devices_list_is_valid(self) -> None:
        self.assertEqual(parse_sensor_configs([]), [])


class AcquisitionSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "config.json"

    def tearDown(self) -> None:
        self.directory.cleanup()

    def _load(self, document: Any) -> AcquisitionSettings:
        self.path.write_text(json.dumps(document))
        return AcquisitionSettings.from_config(self.path)

    def test_reads_every_key(self) -> None:
        settings = self._load(
            {
                "storage": {"database_path": "data/weather.sqlite3"},
                "sensors": {
                    "interval_seconds": 30,
                    "retention_days": 7,
                    "devices": [
                        {
                            "id": "ambient-outdoor-01",
                            "model": "am2302",
                            "gpio": 4,
                            "location_id": "outdoor",
                        }
                    ],
                },
            }
        )

        self.assertEqual(settings.database_path, Path("data/weather.sqlite3"))
        self.assertEqual(settings.interval_seconds, 30)
        self.assertEqual(settings.retention_days, 7)
        self.assertEqual(
            settings.sensors,
            [LocalSensorConfig("ambient-outdoor-01", "am2302", {"gpio": 4}, "outdoor")],
        )
        self.assertEqual((settings.ingest_host, settings.ingest_port), ("0.0.0.0", 8765))

    def test_ingestion_rejects_an_unknown_key(self) -> None:
        with self.assertRaisesRegex(InvalidIngestionConfiguration, "unknown keys: portt"):
            self._load({"ingestion": {"portt": 8765}})

    def test_absent_keys_use_defaults(self) -> None:
        settings = self._load({})

        self.assertEqual(settings.database_path, Path("instance/weather.sqlite3"))
        self.assertEqual(settings.interval_seconds, 60)
        self.assertEqual(settings.retention_days, 30)
        self.assertEqual(settings.sensors, [])
        self.assertEqual((settings.ingest_host, settings.ingest_port), ("0.0.0.0", 8765))

    def test_section_must_be_an_object(self) -> None:
        with self.assertRaisesRegex(InvalidAcquisitionConfiguration, "must be an object"):
            self._load({"sensors": []})

    def test_unknown_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidAcquisitionConfiguration, "intervall_seconds"):
            self._load({"sensors": {"intervall_seconds": 60}})

    def test_interval_and_retention_reject_wrong_types_and_bool(self) -> None:
        for key in ("interval_seconds", "retention_days"):
            for value in ("60", 1.5, True):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(InvalidAcquisitionConfiguration, "integer"):
                        self._load({"sensors": {key: value}})

    def test_interval_and_retention_must_be_positive(self) -> None:
        for key in ("interval_seconds", "retention_days"):
            for value in (0, -1):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(InvalidAcquisitionConfiguration, "positive"):
                        self._load({"sensors": {key: value}})

    def test_ingestion_port_must_be_in_the_tcp_port_range(self) -> None:
        for port in (0, 65536):
            with self.subTest(port=port), self.assertRaisesRegex(
                InvalidIngestionConfiguration, "from 1 to 65535"
            ):
                self._load({"ingestion": {"port": port}})
        for port in (True, "8765"):
            with self.subTest(port=port), self.assertRaisesRegex(
                InvalidIngestionConfiguration, "must be an integer"
            ):
                self._load({"ingestion": {"port": port}})

    def test_example_config_loads(self) -> None:
        example = Path(__file__).resolve().parents[2] / "config.example.json"
        settings = AcquisitionSettings.from_config(example)

        self.assertEqual(settings.sensors, [])


if __name__ == "__main__":
    unittest.main()
