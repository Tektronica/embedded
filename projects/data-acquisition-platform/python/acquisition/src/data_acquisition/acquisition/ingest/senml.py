from math import isfinite, pi

from data_acquisition.shared.errors import InvalidStreamUnit
from data_acquisition.shared.records import ObservationRecord
from data_acquisition.acquisition.catalog import (
    QUDT_UNIT,
    get_stream_profile,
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


def parse_senml_observation(
    instrument_id: str, instrument_type: str, record: dict[str, object]
) -> ObservationRecord:
    allowed = {"id", "observed_at", "n", "u", "v", "quality", "uncertainty"}
    if not {"id", "observed_at", "n", "u", "v"} <= record.keys() or record.keys() - allowed:
        raise ValueError("observation fields are invalid")

    stream_key = record["n"]
    unit_symbol = record["u"]
    value = record["v"]
    if not isinstance(stream_key, str) or not isinstance(unit_symbol, str):
        raise ValueError("observation name and unit must be strings")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("observation value must be numeric")
    observed_at = record["observed_at"]
    if not isinstance(observed_at, str):
        raise ValueError("observed_at must be an ISO 8601 string")
    uncertainty = record.get("uncertainty")
    if uncertainty is not None and (
        isinstance(uncertainty, bool) or not isinstance(uncertainty, (int, float))
    ):
        raise ValueError("uncertainty must be numeric")
    try:
        numeric_value = float(value)
        numeric_uncertainty = float(uncertainty) if uncertainty is not None else None
    except OverflowError as error:
        raise ValueError("observation value and uncertainty must be finite numbers") from error
    if not isfinite(numeric_value) or (
        numeric_uncertainty is not None and not isfinite(numeric_uncertainty)
    ):
        raise ValueError("observation value and uncertainty must be finite numbers")

    try:
        unit, scale, offset = _UNIT_CONVERSIONS[unit_symbol]
    except KeyError as error:
        raise InvalidStreamUnit(f"Unsupported SenML unit {unit_symbol!r}") from error
    stream_profile = get_stream_profile(instrument_type, stream_key)
    if not unit:
        if stream_profile.si_unit not in {
            f"{QUDT_UNIT}MOL-PER-MOL",
            f"{QUDT_UNIT}UNITLESS",
        }:
            raise InvalidStreamUnit(
                f"Stream {stream_key!r} does not accept a unitless SenML value"
            )
        unit = stream_profile.si_unit
    if stream_profile.si_unit != unit:
        raise InvalidStreamUnit(
            f"Stream {stream_key!r} does not accept SenML unit {unit_symbol!r}"
        )

    return ObservationRecord.model_validate(
        {
            "id": record["id"],
            "observed_at": observed_at,
            "instrument_id": instrument_id,
            "stream_key": stream_profile.key,
            "value": numeric_value * scale + offset,
            "quality": record.get("quality", "valid"),
            "uncertainty": numeric_uncertainty * scale if numeric_uncertainty is not None else None,
        }
    )
