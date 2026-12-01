from math import pi

from data_acquisition.shared.errors import InvalidMeasurementUnit
from data_acquisition.shared.measurements import Measurement
from data_acquisition.shared.registry import (
    QUDT_UNIT,
    get_property_definition_by_key,
)

_UNIT_CONVERSIONS: dict[str, tuple[str, float, float]] = {
    "K": (f"{QUDT_UNIT}K", 1.0, 0.0),
    "Cel": (f"{QUDT_UNIT}K", 1.0, 273.15),
    "Pa": (f"{QUDT_UNIT}PA", 1.0, 0.0),
    "m/s": (f"{QUDT_UNIT}M-PER-SEC", 1.0, 0.0),
    "rad": (f"{QUDT_UNIT}RAD", 1.0, 0.0),
    "deg": (f"{QUDT_UNIT}RAD", pi / 180.0, 0.0),
    "V": (f"{QUDT_UNIT}V", 1.0, 0.0),
    "m": (f"{QUDT_UNIT}M", 1.0, 0.0),
    "lx": (f"{QUDT_UNIT}LUX", 1.0, 0.0),
    "count": (f"{QUDT_UNIT}NUM", 1.0, 0.0),
    "/": ("", 1.0, 0.0),
    "%": (f"{QUDT_UNIT}UNITLESS", 0.01, 0.0),
    "%RH": (f"{QUDT_UNIT}UNITLESS", 0.01, 0.0),
}


def parse_senml_measurement(
    sensor_id: str, sensor_type: str, record: dict[str, object]
) -> Measurement:
    allowed = {"id", "observed_at", "n", "u", "v", "quality", "uncertainty"}
    if not {"id", "observed_at", "n", "u", "v"} <= record.keys() or record.keys() - allowed:
        raise ValueError("measurement fields are invalid")

    property_key = record["n"]
    unit_symbol = record["u"]
    value = record["v"]
    if not isinstance(property_key, str) or not isinstance(unit_symbol, str):
        raise ValueError("measurement name and unit must be strings")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("measurement value must be numeric")
    observed_at = record["observed_at"]
    if not isinstance(observed_at, str):
        raise ValueError("observed_at must be an ISO 8601 string")
    uncertainty = record.get("uncertainty")
    if uncertainty is not None and (
        isinstance(uncertainty, bool) or not isinstance(uncertainty, (int, float))
    ):
        raise ValueError("uncertainty must be numeric")

    try:
        unit, scale, offset = _UNIT_CONVERSIONS[unit_symbol]
    except KeyError as error:
        raise InvalidMeasurementUnit(f"Unsupported SenML unit {unit_symbol!r}") from error
    property_definition = get_property_definition_by_key(sensor_type, property_key)
    if not unit:
        if property_definition.si_unit not in {
            f"{QUDT_UNIT}MOL-PER-MOL",
            f"{QUDT_UNIT}UNITLESS",
        }:
            raise InvalidMeasurementUnit(
                f"Property {property_key!r} does not accept a unitless SenML value"
            )
        unit = property_definition.si_unit
    if property_definition.si_unit != unit:
        raise InvalidMeasurementUnit(
            f"Property {property_key!r} does not accept SenML unit {unit_symbol!r}"
        )

    return Measurement.model_validate(
        {
            "id": record["id"],
            "observed_at": observed_at,
            "sensor_id": sensor_id,
            "property_id": property_definition.property_id,
            "value": float(value) * scale + offset,
            "unit": unit,
            "quality": record.get("quality", "valid"),
            "uncertainty": float(uncertainty) * scale if uncertainty is not None else None,
        }
    )
