from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from data_acquisition.shared.registry import QUANTITY_KIND, PropertyDefinition

TEMPERATURE_QUANTITY_KIND = f"{QUANTITY_KIND}Temperature"


@dataclass(frozen=True)
class UnitConversion:
    unit: str
    scale: float
    offset: float

    def apply(self, si_value: float) -> float:
        return si_value * self.scale + self.offset


@dataclass(frozen=True)
class UnitSystem:
    """Converts stored SI values for presentation. A quantity kind with no conversion keeps the property's own display unit."""

    key: str
    code: str
    temperature_symbol: str
    conversions: Mapping[str, UnitConversion]

    def value(self, prop: PropertyDefinition, si_value: float) -> float:
        conversion = self.conversions.get(prop.quantity_kind_uri)
        return conversion.apply(si_value) if conversion else prop.display_value(si_value)

    def unit(self, prop: PropertyDefinition) -> str:
        conversion = self.conversions.get(prop.quantity_kind_uri)
        return conversion.unit if conversion else prop.display_unit


CELSIUS = UnitSystem("celsius", "c", "°C", MappingProxyType({}))
FAHRENHEIT = UnitSystem(
    "fahrenheit",
    "f",
    "°F",
    MappingProxyType({f"{QUANTITY_KIND}Temperature": UnitConversion("°F", 9 / 5, -273.15 * 9 / 5 + 32)}),
)

UNIT_SYSTEMS = MappingProxyType({system.key: system for system in (CELSIUS, FAHRENHEIT)})


def format_property_value(
    prop: PropertyDefinition,
    units: UnitSystem,
    value: float,
    *,
    delta: bool = False,
) -> str:
    """Formats a property value in the selected unit and an alternate temperature unit."""
    if prop.quantity_kind_uri != TEMPERATURE_QUANTITY_KIND:
        unit = units.unit(prop)
        unit_suffix = f" {unit}" if unit else ""
        return f"{value:+.1f}{unit_suffix}" if delta else f"{value:.1f}{unit_suffix}"

    if units.key == CELSIUS.key:
        primary = f"{value:+.1f} °C" if delta else f"{value:.1f} °C"
        alternate = value * 9 / 5 if delta else celsius_to_fahrenheit(value)
        alternate_text = f"{alternate:+.1f}" if delta else f"{alternate:.1f}"
        return f"{primary} ({alternate_text} °F)"

    primary = f"{value:+.1f} °F" if delta else f"{value:.1f} °F"
    alternate = value * 5 / 9 if delta else fahrenheit_to_celsius(value)
    alternate_text = f"{alternate:+.1f}" if delta else f"{alternate:.1f}"
    return f"{primary} ({alternate_text} °C)"


def format_property_range(
    prop: PropertyDefinition,
    units: UnitSystem,
    minimum: float,
    maximum: float,
) -> str:
    """Formats a property range consistently with format_property_value."""
    if prop.quantity_kind_uri != TEMPERATURE_QUANTITY_KIND:
        unit = units.unit(prop)
        unit_suffix = f" {unit}" if unit else ""
        return f"{minimum:.1f} / {maximum:.1f}{unit_suffix}"

    if units.key == CELSIUS.key:
        return (
            f"{minimum:.1f} / {maximum:.1f} °C "
            f"({celsius_to_fahrenheit(minimum):.1f} / {celsius_to_fahrenheit(maximum):.1f} °F)"
        )

    minimum_celsius = fahrenheit_to_celsius(minimum)
    maximum_celsius = fahrenheit_to_celsius(maximum)
    return (
        f"{minimum:.1f} / {maximum:.1f} °F "
        f"({minimum_celsius:.1f} / {maximum_celsius:.1f} °C)"
    )


def celsius_to_fahrenheit(value: float) -> float:
    return value * 9 / 5 + 32


def fahrenheit_to_celsius(value: float) -> float:
    return (value - 32) * 5 / 9


def unit_system_for_code(code: str | None) -> UnitSystem | None:
    return next((system for system in UNIT_SYSTEMS.values() if system.code == code), None)
