from dataclasses import dataclass
from types import MappingProxyType

from data_acquisition.shared.errors import InvalidStreamUnit, UnknownStream, UnknownInstrumentType

QUDT_UNIT = "http://qudt.org/vocab/unit/"
QUANTITY_KIND = "http://qudt.org/vocab/quantitykind/"


@dataclass(frozen=True)
class StreamProfile:
    key: str
    label: str
    quantity_kind_uri: str
    si_unit: str
    display_unit: str
    display_scale: float = 1.0
    display_offset: float = 0.0

@dataclass(frozen=True)
class InstrumentProfile:
    key: str
    label: str
    primary_stream: StreamProfile
    streams: tuple[StreamProfile, ...]


def _stream_profile(
    key: str,
    label: str,
    quantity_kind: str,
    unit: str,
    display_unit: str,
    scale: float = 1.0,
    offset: float = 0.0,
) -> StreamProfile:
    return StreamProfile(
        key=key,
        label=label,
        quantity_kind_uri=f"{QUANTITY_KIND}{quantity_kind}",
        si_unit=f"{QUDT_UNIT}{unit}",
        display_unit=display_unit,
        display_scale=scale,
        display_offset=offset,
    )


TEMPERATURE = _stream_profile("air-temperature", "Temperature", "Temperature", "K", "°C", offset=-273.15)
RELATIVE_HUMIDITY = _stream_profile("relative-humidity", "Relative humidity", "RelativeHumidity", "UNITLESS", "%", 100)
PRESSURE = _stream_profile("air-pressure", "Pressure", "Pressure", "PA", "hPa", 0.01)
TVOC = _stream_profile("tvoc", "TVOC", "MoleFraction", "MOL-PER-MOL", "ppm", 1_000_000)
EQUIVALENT_CO2 = _stream_profile("equivalent-co2", "Equivalent CO₂", "MoleFraction", "MOL-PER-MOL", "ppm", 1_000_000)
WIND_SPEED = _stream_profile("wind-speed", "Wind speed", "Speed", "M-PER-SEC", "m/s")
WIND_GUST = _stream_profile("wind-gust", "Gust", "Speed", "M-PER-SEC", "m/s")
WIND_DIRECTION = _stream_profile("wind-direction", "Direction", "Angle", "RAD", "°", 57.2957795131)
ADC_VOLTAGE = _stream_profile("adc-voltage", "ADC voltage", "Voltage", "V", "V")
RAINFALL_ACCUMULATION = _stream_profile("rainfall-accumulation", "Accumulation", "Length", "M", "mm", 1000)
RAINFALL_RATE = _stream_profile("rainfall-rate", "Rate", "Velocity", "M-PER-SEC", "mm/h", 3_600_000)
UV_INDEX = _stream_profile("uv-index", "UV index", "DimensionlessRatio", "UNITLESS", "")
ILLUMINANCE = _stream_profile("illuminance", "Illuminance", "Illuminance", "LUX", "lx")
SOIL_MOISTURE = _stream_profile("soil-moisture", "Moisture", "DimensionlessRatio", "UNITLESS", "%", 100)
LIGHTNING_COUNT = _stream_profile("lightning-count", "Interrupts", "Count", "NUM", "events")
LIGHTNING_DISTANCE = _stream_profile("lightning-distance", "Last distance", "Length", "M", "km", 0.001)

INSTRUMENT_PROFILES = MappingProxyType({
    definition.key: definition
    for definition in (
        InstrumentProfile("temperature_humidity", "Temperature and humidity", TEMPERATURE, (TEMPERATURE, RELATIVE_HUMIDITY)),
        InstrumentProfile("pressure", "Pressure", PRESSURE, (TEMPERATURE, RELATIVE_HUMIDITY, PRESSURE)),
        InstrumentProfile("air_quality", "Air quality", EQUIVALENT_CO2, (TVOC, EQUIVALENT_CO2)),
        InstrumentProfile("wind", "Wind", WIND_SPEED, (WIND_SPEED, WIND_GUST, WIND_DIRECTION, ADC_VOLTAGE)),
        InstrumentProfile("rainfall", "Rainfall", RAINFALL_ACCUMULATION, (RAINFALL_ACCUMULATION, RAINFALL_RATE)),
        InstrumentProfile("uv", "UV", UV_INDEX, (UV_INDEX,)),
        InstrumentProfile("light", "Illuminance", ILLUMINANCE, (ILLUMINANCE,)),
        InstrumentProfile("probe_temperature", "Probe temperature", TEMPERATURE, (TEMPERATURE,)),
        InstrumentProfile("soil_moisture", "Soil moisture", SOIL_MOISTURE, (SOIL_MOISTURE, ADC_VOLTAGE)),
        InstrumentProfile("lightning", "Lightning", LIGHTNING_COUNT, (LIGHTNING_COUNT, LIGHTNING_DISTANCE)),
    )
})


def get_instrument_profile(instrument_type: str) -> InstrumentProfile:
    try:
        return INSTRUMENT_PROFILES[instrument_type]
    except KeyError as error:
        raise UnknownInstrumentType(instrument_type) from error


def get_stream_profile(instrument_type: str, stream_key: str) -> StreamProfile:
    profile = get_instrument_profile(instrument_type)
    for stream in profile.streams:
        if stream.key == stream_key:
            return stream
    raise UnknownStream(
        f"Stream {stream_key!r} is not supported by instrument type {instrument_type!r}"
    )


def validate_stream_unit(
    instrument_type: str, stream_key: str, unit: str
) -> StreamProfile:
    stream = get_stream_profile(instrument_type, stream_key)
    if unit != stream.si_unit:
        raise InvalidStreamUnit(f"Stream {stream_key!r} requires unit {stream.si_unit!r}")
    return stream
