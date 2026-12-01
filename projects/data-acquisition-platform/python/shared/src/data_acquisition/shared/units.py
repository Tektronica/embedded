from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from data_acquisition.shared.records import StreamDefinition

TEMPERATURE_QUANTITY_KIND = "http://qudt.org/vocab/quantitykind/Temperature"


@dataclass(frozen=True)
class UnitSystem:
    key: str
    code: str
    temperature_symbol: str

    def value(self, stream: StreamDefinition, canonical_value: float) -> float:
        if self._is_temperature(stream) and self.key == "fahrenheit":
            return canonical_value * 9 / 5 - 459.67
        scale = _metadata_number(stream.metadata, "display_scale", 1.0)
        offset = _metadata_number(stream.metadata, "display_offset", 0.0)
        return canonical_value * scale + offset

    def unit(self, stream: StreamDefinition) -> str:
        if self._is_temperature(stream) and self.key == "fahrenheit":
            return "°F"
        unit = stream.metadata.get("display_unit")
        return unit if isinstance(unit, str) else stream.unit

    @staticmethod
    def _is_temperature(stream: StreamDefinition) -> bool:
        quantity_kind = stream.metadata.get("quantity_kind_uri")
        return quantity_kind == TEMPERATURE_QUANTITY_KIND


CELSIUS = UnitSystem("celsius", "c", "°C")
FAHRENHEIT = UnitSystem("fahrenheit", "f", "°F")
UNIT_SYSTEMS: Mapping[str, UnitSystem] = MappingProxyType(
    {system.key: system for system in (CELSIUS, FAHRENHEIT)}
)


def format_stream_value(
    stream: StreamDefinition,
    units: UnitSystem,
    value: float,
    *,
    delta: bool = False,
) -> str:
    if not UnitSystem._is_temperature(stream):
        symbol = units.unit(stream)
        suffix = f" {symbol}" if symbol else ""
        return f"{value:+.1f}{suffix}" if delta else f"{value:.1f}{suffix}"

    if units.key == CELSIUS.key:
        primary = f"{value:+.1f} °C" if delta else f"{value:.1f} °C"
        alternate = value * 9 / 5 if delta else celsius_to_fahrenheit(value)
        alternate_text = f"{alternate:+.1f}" if delta else f"{alternate:.1f}"
        return f"{primary} ({alternate_text} °F)"

    primary = f"{value:+.1f} °F" if delta else f"{value:.1f} °F"
    alternate = value * 5 / 9 if delta else fahrenheit_to_celsius(value)
    alternate_text = f"{alternate:+.1f}" if delta else f"{alternate:.1f}"
    return f"{primary} ({alternate_text} °C)"


def format_stream_range(
    stream: StreamDefinition,
    units: UnitSystem,
    minimum: float,
    maximum: float,
) -> str:
    if not UnitSystem._is_temperature(stream):
        symbol = units.unit(stream)
        suffix = f" {symbol}" if symbol else ""
        return f"{minimum:.1f} / {maximum:.1f}{suffix}"

    if units.key == CELSIUS.key:
        return (
            f"{minimum:.1f} / {maximum:.1f} °C "
            f"({celsius_to_fahrenheit(minimum):.1f} / "
            f"{celsius_to_fahrenheit(maximum):.1f} °F)"
        )

    return (
        f"{minimum:.1f} / {maximum:.1f} °F "
        f"({fahrenheit_to_celsius(minimum):.1f} / "
        f"{fahrenheit_to_celsius(maximum):.1f} °C)"
    )


def celsius_to_fahrenheit(value: float) -> float:
    return value * 9 / 5 + 32


def fahrenheit_to_celsius(value: float) -> float:
    return (value - 32) * 5 / 9


def unit_system_for_code(code: str | None) -> UnitSystem | None:
    return next((system for system in UNIT_SYSTEMS.values() if system.code == code), None)


def _metadata_number(metadata: Mapping[str, object], key: str, default: float) -> float:
    value = metadata.get(key, default)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default
