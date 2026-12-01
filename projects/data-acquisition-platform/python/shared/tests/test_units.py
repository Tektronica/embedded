import unittest

from data_acquisition.shared.records import StreamDefinition
from data_acquisition.shared.units import (
    CELSIUS,
    FAHRENHEIT,
    TEMPERATURE_QUANTITY_KIND,
    UNIT_SYSTEMS,
    format_stream_range,
    format_stream_value,
    unit_system_for_code,
)

TEMPERATURE = StreamDefinition(
    instrument_id="ambient",
    stream_key="air-temperature",
    value_type="number",
    unit="http://qudt.org/vocab/unit/K",
    metadata={
        "label": "Temperature",
        "quantity_kind_uri": TEMPERATURE_QUANTITY_KIND,
        "display_unit": "°C",
        "display_scale": 1.0,
        "display_offset": -273.15,
    },
)
RELATIVE_HUMIDITY = StreamDefinition(
    instrument_id="ambient",
    stream_key="relative-humidity",
    value_type="number",
    unit="http://qudt.org/vocab/unit/UNITLESS",
    metadata={"display_unit": "%", "display_scale": 100.0},
)
PRESSURE = StreamDefinition(
    instrument_id="pressure",
    stream_key="air-pressure",
    value_type="number",
    unit="http://qudt.org/vocab/unit/PA",
    metadata={"display_unit": "hPa", "display_scale": 0.01},
)


class ConversionTests(unittest.TestCase):
    def test_kelvin_converts_to_fahrenheit_from_si(self) -> None:
        self.assertAlmostEqual(FAHRENHEIT.value(TEMPERATURE, 293.15), 68.0)
        self.assertAlmostEqual(FAHRENHEIT.value(TEMPERATURE, 273.15), 32.0)
        self.assertEqual(FAHRENHEIT.unit(TEMPERATURE), "°F")

    def test_kelvin_converts_to_celsius(self) -> None:
        self.assertEqual(CELSIUS.value(TEMPERATURE, 273.15), 0.0)
        self.assertEqual(CELSIUS.unit(TEMPERATURE), "°C")

    def test_streams_use_their_display_scale_and_unit(self) -> None:
        for system in (CELSIUS, FAHRENHEIT):
            with self.subTest(system=system.key):
                self.assertAlmostEqual(system.value(RELATIVE_HUMIDITY, 0.4), 40.0)
                self.assertEqual(system.unit(RELATIVE_HUMIDITY), "%")
                self.assertAlmostEqual(system.value(PRESSURE, 101300.0), 1013.0)
                self.assertEqual(system.unit(PRESSURE), "hPa")

    def test_temperature_value_formats_both_temperature_units(self) -> None:
        self.assertEqual(
            format_stream_value(TEMPERATURE, CELSIUS, 20.0), "20.0 °C (68.0 °F)"
        )
        self.assertEqual(
            format_stream_value(TEMPERATURE, FAHRENHEIT, 68.0), "68.0 °F (20.0 °C)"
        )

    def test_temperature_delta_and_range_format_in_both_units(self) -> None:
        self.assertEqual(
            format_stream_value(TEMPERATURE, CELSIUS, 2.0, delta=True),
            "+2.0 °C (+3.6 °F)",
        )
        self.assertEqual(
            format_stream_value(TEMPERATURE, FAHRENHEIT, -3.6, delta=True),
            "-3.6 °F (-2.0 °C)",
        )
        self.assertEqual(
            format_stream_range(TEMPERATURE, CELSIUS, 10.0, 30.0),
            "10.0 / 30.0 °C (50.0 / 86.0 °F)",
        )
        self.assertEqual(
            format_stream_range(TEMPERATURE, FAHRENHEIT, 50.0, 86.0),
            "50.0 / 86.0 °F (10.0 / 30.0 °C)",
        )

    def test_non_temperature_value_does_not_add_an_alternate_unit(self) -> None:
        self.assertEqual(format_stream_value(RELATIVE_HUMIDITY, CELSIUS, 40.0), "40.0 %")


class LookupTests(unittest.TestCase):
    def test_codes_map_to_systems(self) -> None:
        self.assertIs(unit_system_for_code("c"), CELSIUS)
        self.assertIs(unit_system_for_code("f"), FAHRENHEIT)

    def test_unknown_codes_map_to_none(self) -> None:
        for code in (None, "", "k", "F"):
            with self.subTest(code=code):
                self.assertIsNone(unit_system_for_code(code))

    def test_systems_are_keyed_by_configuration_value(self) -> None:
        self.assertEqual(set(UNIT_SYSTEMS), {"celsius", "fahrenheit"})


if __name__ == "__main__":
    unittest.main()
