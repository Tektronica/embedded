import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from data_acquisition.acquisition.config import (
    LocalInstrumentConfig,
    parse_local_instruments,
)
from data_acquisition.acquisition.errors import (
    InvalidAcquisitionConfiguration,
    InvalidIngestionConfiguration,
    InvalidInstrumentConfiguration,
)
from data_acquisition.acquisition.settings import AcquisitionSettings
from data_acquisition.acquisition.sources.local.detection import InstrumentDetector
from data_acquisition.acquisition.sources.local.factory import (
    DEFAULT_BUILDERS,
    InstrumentFactory,
)
from data_acquisition.shared.records import ObservationRecord


class StubInstrument:
    instrument_type = "temperature_humidity"

    def __init__(self, instrument_id: str, readable: bool) -> None:
        self.instrument_id = instrument_id
        self.readable = readable
        self.closed = False

    def read(self) -> list[ObservationRecord]:
        if not self.readable:
            raise RuntimeError("no response on GPIO 4")
        return []

    def close(self) -> None:
        self.closed = True


class InstrumentDetectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.built: list[StubInstrument] = []

        def present(
            instrument_id: str, options: dict[str, Any], factory: InstrumentFactory
        ) -> StubInstrument:
            instrument = StubInstrument(instrument_id, readable=True)
            self.built.append(instrument)
            return instrument

        def unplugged(
            instrument_id: str, options: dict[str, Any], factory: InstrumentFactory
        ) -> StubInstrument:
            instrument = StubInstrument(instrument_id, readable=False)
            self.built.append(instrument)
            return instrument

        def missing_bus(
            instrument_id: str, options: dict[str, Any], factory: InstrumentFactory
        ) -> StubInstrument:
            raise OSError("No I2C device at address: 0x76")

        self.factory = InstrumentFactory(
            {"present": present, "unplugged": unplugged, "missing-bus": missing_bus}
        )

    def test_keeps_only_instruments_that_answer(self) -> None:
        configs = [
            LocalInstrumentConfig("a", "temperature_humidity", "present"),
            LocalInstrumentConfig("b", "temperature_humidity", "unplugged"),
            LocalInstrumentConfig("c", "temperature_humidity", "missing-bus"),
        ]

        detected = InstrumentDetector(self.factory).detect(configs)

        self.assertEqual([item.instrument.instrument_id for item in detected], ["a"])
        self.assertTrue(self.built[1].closed)

    def test_keeps_location_and_name_metadata_with_detected_instrument(self) -> None:
        config = LocalInstrumentConfig(
            "ambient-outdoor-01",
            "temperature_humidity",
            "present",
            location_id="outdoor",
            display_name="Outdoor ambient",
        )

        detected = InstrumentDetector(self.factory).detect([config])

        self.assertEqual(detected[0].location_id, "outdoor")
        self.assertEqual(detected[0].display_name, "Outdoor ambient")

    def test_rejects_mismatch_between_configured_type_and_adapter(self) -> None:
        config = LocalInstrumentConfig("a", "pressure", "present")

        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "produces type"):
            InstrumentDetector(self.factory).detect([config])

        self.assertTrue(self.built[0].closed)

    def test_unknown_adapter_is_a_configuration_error(self) -> None:
        with self.assertRaises(InvalidInstrumentConfiguration):
            InstrumentDetector(self.factory).detect(
                [LocalInstrumentConfig("a", "temperature_humidity", "made-up")]
            )

    def test_invalid_option_value_is_not_treated_as_missing_hardware(self) -> None:
        with self.assertRaises(InvalidInstrumentConfiguration):
            InstrumentFactory().build(
                LocalInstrumentConfig(
                    "sensor-am2302",
                    "temperature_humidity",
                    "am2302",
                    {"gpio": "four"},
                )
            )


class InstrumentFactoryTests(unittest.TestCase):
    def test_am2302_configured_gpio_is_passed_to_the_adapter(self) -> None:
        config = LocalInstrumentConfig(
            "sensor-am2302", "temperature_humidity", "am2302", {"gpio": 4}
        )

        with patch(
            "data_acquisition.acquisition.sources.local.adapters.am2302.AM2302Sensor"
        ) as adapter:
            InstrumentFactory().build(config)

        adapter.assert_called_once_with(instrument_id="sensor-am2302", gpio_pin=4)

    def test_every_supported_adapter_has_a_builder(self) -> None:
        self.assertEqual(
            set(DEFAULT_BUILDERS),
            {
                "am2302",
                "bme280",
                "sgp30",
                "veml6075",
                "bh1750",
                "ds18b20",
                "as3935",
                "anemometer",
                "rain-gauge",
                "wind-vane",
                "soil-moisture",
            },
        )

    def test_unknown_option_is_rejected_before_touching_hardware(self) -> None:
        config = LocalInstrumentConfig(
            "sensor-am2302", "temperature_humidity", "am2302", {"pin": 4}
        )
        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "unknown options: pin"):
            InstrumentFactory().build(config)

    def test_wrong_option_type_and_range_are_configuration_errors(self) -> None:
        for options in ({"gpio": "four"}, {"gpio": 40}):
            with self.subTest(options=options):
                config = LocalInstrumentConfig(
                    "sensor-am2302", "temperature_humidity", "am2302", options
                )
                with self.assertRaises(InvalidInstrumentConfiguration):
                    InstrumentFactory().build(config)

    def test_nonfinite_calibration_is_a_configuration_error(self) -> None:
        config = LocalInstrumentConfig(
            "wind",
            "wind",
            "anemometer",
            {"meters_per_second_per_hz": float("nan")},
        )
        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "must be finite"):
            InstrumentFactory().build(config)


class LocalInstrumentConfigTests(unittest.TestCase):
    def test_parses_instruments_with_adapter_options_and_metadata(self) -> None:
        configs = parse_local_instruments(
            [
                {
                    "instrument_id": "ambient-outdoor-01",
                    "instrument_type": "temperature_humidity",
                    "adapter": "am2302",
                    "gpio": 4,
                    "location_id": "outdoor",
                    "display_name": "Outdoor ambient",
                },
                {
                    "instrument_id": "pressure-01",
                    "instrument_type": "pressure",
                    "adapter": "bme280",
                    "i2c_address": 119,
                },
            ]
        )

        self.assertEqual(
            configs[0],
            LocalInstrumentConfig(
                "ambient-outdoor-01",
                "temperature_humidity",
                "am2302",
                {"gpio": 4},
                "outdoor",
                "Outdoor ambient",
            ),
        )
        self.assertEqual(configs[1].options, {"i2c_address": 119})

    def test_duplicate_ids_are_rejected(self) -> None:
        entry = {
            "instrument_type": "temperature_humidity",
            "adapter": "am2302",
        }
        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "unique"):
            parse_local_instruments(
                [
                    {"instrument_id": "a", **entry},
                    {"instrument_id": "a", **entry},
                ]
            )

    def test_instruments_must_be_an_array_of_objects(self) -> None:
        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "array of objects"):
            parse_local_instruments("not an array")
        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "JSON object"):
            parse_local_instruments(["am2302"])

    def test_required_identifiers_must_be_nonempty_strings(self) -> None:
        for key in ("instrument_id", "instrument_type", "adapter"):
            with self.subTest(key=key):
                entry = {
                    "instrument_id": "sensor-1",
                    "instrument_type": "temperature_humidity",
                    "adapter": "am2302",
                }
                entry[key] = ""
                with self.assertRaises(InvalidInstrumentConfiguration):
                    parse_local_instruments([entry])

    def test_duplicate_config_keys_and_old_shape_are_not_accepted(self) -> None:
        with self.assertRaisesRegex(InvalidInstrumentConfiguration, "needs a non-empty instrument_id"):
            parse_local_instruments([{"id": "sensor-1", "model": "am2302"}])

    def test_location_id_and_display_name_must_be_nonempty_trimmed_strings(self) -> None:
        for key in ("location_id", "display_name"):
            for value in ("", " outdoors", 4):
                with self.subTest(key=key, value=value):
                    entry = {
                        "instrument_id": "sensor-1",
                        "instrument_type": "temperature_humidity",
                        "adapter": "am2302",
                        key: value,
                    }
                    with self.assertRaises(InvalidInstrumentConfiguration):
                        parse_local_instruments([entry])

    def test_empty_instrument_list_is_valid(self) -> None:
        self.assertEqual(parse_local_instruments([]), [])


class AcquisitionSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "config.json"

    def tearDown(self) -> None:
        self.directory.cleanup()

    def _load(self, document: Any) -> AcquisitionSettings:
        self.path.write_text(json.dumps(document))
        return AcquisitionSettings.from_config(self.path)

    def test_reads_acquisition_and_ingestion_settings(self) -> None:
        settings = self._load(
            {
                "storage": {"database_path": "data/platform.sqlite3"},
                "acquisition": {
                    "poll_interval_seconds": 30,
                    "retention_days": 7,
                    "local_instruments": [
                        {
                            "instrument_id": "ambient-outdoor-01",
                            "instrument_type": "temperature_humidity",
                            "adapter": "am2302",
                            "gpio": 4,
                            "location_id": "outdoor",
                        }
                    ],
                },
            }
        )

        self.assertEqual(settings.database_path, Path("data/platform.sqlite3"))
        self.assertEqual(settings.poll_interval_seconds, 30)
        self.assertEqual(settings.retention_days, 7)
        self.assertEqual(
            settings.local_instruments,
            [
                LocalInstrumentConfig(
                    "ambient-outdoor-01",
                    "temperature_humidity",
                    "am2302",
                    {"gpio": 4},
                    "outdoor",
                )
            ],
        )
        self.assertEqual((settings.ingest_host, settings.ingest_port), ("0.0.0.0", 8765))

    def test_ingestion_rejects_an_unknown_key(self) -> None:
        with self.assertRaisesRegex(InvalidIngestionConfiguration, "unknown keys: portt"):
            self._load({"ingestion": {"portt": 8765}})

    def test_absent_keys_use_defaults(self) -> None:
        settings = self._load({})

        self.assertEqual(settings.database_path, Path("instance/platform.sqlite3"))
        self.assertEqual(settings.poll_interval_seconds, 60)
        self.assertEqual(settings.retention_days, 30)
        self.assertEqual(settings.local_instruments, [])
        self.assertEqual((settings.ingest_host, settings.ingest_port), ("0.0.0.0", 8765))

    def test_acquisition_section_must_be_an_object_and_rejects_unknown_keys(self) -> None:
        with self.assertRaisesRegex(InvalidAcquisitionConfiguration, "must be an object"):
            self._load({"acquisition": []})
        with self.assertRaisesRegex(InvalidAcquisitionConfiguration, "intervall_seconds"):
            self._load({"acquisition": {"intervall_seconds": 60}})

    def test_interval_and_retention_must_be_positive_integers(self) -> None:
        for key in ("poll_interval_seconds", "retention_days"):
            for value in ("60", 1.5, True, 0, -1):
                with self.subTest(key=key, value=value):
                    with self.assertRaises(InvalidAcquisitionConfiguration):
                        self._load({"acquisition": {key: value}})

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

        self.assertEqual(
            settings.local_instruments,
            [
                LocalInstrumentConfig(
                    "ambient-outdoor-01",
                    "temperature_humidity",
                    "am2302",
                    {"gpio": 4},
                    "outdoor",
                    "Outdoor ambient",
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
