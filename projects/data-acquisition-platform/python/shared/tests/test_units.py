import unittest

from data_acquisition.shared.registry import PRESSURE, RELATIVE_HUMIDITY, TEMPERATURE
from data_acquisition.shared.units import (
    CELSIUS,
    FAHRENHEIT,
    UNIT_SYSTEMS,
    format_property_range,
    format_property_value,
    unit_system_for_code,
)


class ConversionTests(unittest.TestCase):
    def test_kelvin_converts_to_fahrenheit_from_si(self) -> None:
        self.assertAlmostEqual(FAHRENHEIT.value(TEMPERATURE, 293.15), 68.0)
        self.assertAlmostEqual(FAHRENHEIT.value(TEMPERATURE, 273.15), 32.0)
        self.assertEqual(FAHRENHEIT.unit(TEMPERATURE), "°F")

    def test_kelvin_converts_to_celsius(self) -> None:
        self.assertEqual(CELSIUS.value(TEMPERATURE, 273.15), 0.0)
        self.assertEqual(CELSIUS.unit(TEMPERATURE), "°C")

    def test_properties_without_a_registered_conversion_keep_their_display_values(self) -> None:
        for system in (CELSIUS, FAHRENHEIT):
            with self.subTest(system=system.key):
                self.assertAlmostEqual(system.value(RELATIVE_HUMIDITY, 0.4), 40.0)
                self.assertEqual(system.unit(RELATIVE_HUMIDITY), "%")
                self.assertAlmostEqual(system.value(PRESSURE, 101300.0), 1013.0)
                self.assertEqual(system.unit(PRESSURE), "hPa")

    def test_default_display_value_round_trips_through_si(self) -> None:
        self.assertAlmostEqual(TEMPERATURE.si_value(35.0), 308.15)
        self.assertAlmostEqual(PRESSURE.si_value(1013.0), 101300.0)

    def test_temperature_value_formats_both_temperature_units(self) -> None:
        self.assertEqual(format_property_value(TEMPERATURE, CELSIUS, 20.0), "20.0 °C (68.0 °F)")
        self.assertEqual(format_property_value(TEMPERATURE, FAHRENHEIT, 68.0), "68.0 °F (20.0 °C)")

    def test_temperature_delta_formats_both_temperature_units(self) -> None:
        self.assertEqual(format_property_value(TEMPERATURE, CELSIUS, 2.0, delta=True), "+2.0 °C (+3.6 °F)")
        self.assertEqual(format_property_value(TEMPERATURE, CELSIUS, -2.0, delta=True), "-2.0 °C (-3.6 °F)")
        self.assertEqual(format_property_value(TEMPERATURE, FAHRENHEIT, 3.6, delta=True), "+3.6 °F (+2.0 °C)")
        self.assertEqual(format_property_value(TEMPERATURE, FAHRENHEIT, -3.6, delta=True), "-3.6 °F (-2.0 °C)")

    def test_temperature_range_formats_both_temperature_units(self) -> None:
        self.assertEqual(
            format_property_range(TEMPERATURE, CELSIUS, 10.0, 30.0),
            "10.0 / 30.0 °C (50.0 / 86.0 °F)",
        )
        self.assertEqual(
            format_property_range(TEMPERATURE, FAHRENHEIT, 50.0, 86.0),
            "50.0 / 86.0 °F (10.0 / 30.0 °C)",
        )

    def test_non_temperature_value_does_not_add_an_alternate_unit(self) -> None:
        self.assertEqual(format_property_value(RELATIVE_HUMIDITY, CELSIUS, 40.0), "40.0 %")


class LookupTests(unittest.TestCase):
    def test_codes_map_to_systems(self) -> None:
        self.assertIs(unit_system_for_code("c"), CELSIUS)
        self.assertIs(unit_system_for_code("f"), FAHRENHEIT)

    def test_unknown_codes_map_to_none(self) -> None:
        for code in (None, "", "k", "F"):
            with self.subTest(code=code):
                self.assertIsNone(unit_system_for_code(code))

    def test_registry_is_keyed_by_config_value(self) -> None:
        self.assertEqual(set(UNIT_SYSTEMS), {"celsius", "fahrenheit"})


if __name__ == "__main__":
    unittest.main()
