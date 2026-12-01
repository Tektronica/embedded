from collections.abc import Callable, Mapping
from dataclasses import dataclass
from math import isfinite
from typing import Any

from data_acquisition.acquisition.config import LocalInstrumentConfig
from data_acquisition.acquisition.sources.local.contracts import LocalInstrument
from data_acquisition.acquisition.errors import InvalidInstrumentConfiguration

Builder = Callable[[str, dict[str, Any], "InstrumentFactory"], LocalInstrument]


@dataclass(frozen=True)
class OptionSpec:
    argument: str
    kind: type[int] | type[float]
    minimum: float | None = None
    maximum: float | None = None
    minimum_exclusive: bool = False


def _int(
    argument: str,
    minimum: int | None = None,
    maximum: int | None = None,
) -> OptionSpec:
    return OptionSpec(argument, int, minimum, maximum)


def _float(
    argument: str,
    minimum: float | None = None,
    maximum: float | None = None,
    minimum_exclusive: bool = False,
) -> OptionSpec:
    return OptionSpec(argument, float, minimum, maximum, minimum_exclusive)


class InstrumentFactory:
    """Builds local instrument adapters from configuration."""

    def __init__(self, builders: Mapping[str, Builder] | None = None) -> None:
        self._builders = dict(builders) if builders is not None else dict(DEFAULT_BUILDERS)
        self._adcs: dict[int, Any] = {}

    @property
    def models(self) -> tuple[str, ...]:
        return tuple(sorted(self._builders))

    def build(self, config: LocalInstrumentConfig) -> LocalInstrument:
        builder = self._builders.get(config.adapter)
        if builder is None:
            raise InvalidInstrumentConfiguration(
                f"Instrument {config.instrument_id!r} has unknown adapter "
                f"{config.adapter!r}. "
                f"Known models: {', '.join(self.models)}"
            )
        return builder(config.instrument_id, dict(config.options), self)

    def adc(self, address: int) -> Any:
        """One ADS1115 per I2C address, shared by every analog sensor wired to it."""
        if address not in self._adcs:
            from data_acquisition.acquisition.sources.local.adapters.analog import ADS1115

            self._adcs[address] = ADS1115(address=address)
        return self._adcs[address]


def _take(
    options: dict[str, Any],
    instrument_id: str,
    allowed: Mapping[str, OptionSpec],
) -> dict[str, Any]:
    """Validate model options, then map config names to adapter constructor names."""
    unknown = set(options) - set(allowed)
    if unknown:
        raise InvalidInstrumentConfiguration(
        f"Instrument {instrument_id!r} has unknown options: {', '.join(sorted(unknown))}"
        )

    result: dict[str, Any] = {}
    for key, value in options.items():
        spec = allowed[key]
        if spec.kind is int:
            valid_type = isinstance(value, int) and not isinstance(value, bool)
        else:
            valid_type = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not valid_type:
            raise InvalidInstrumentConfiguration(
                f"Instrument {instrument_id!r} option {key!r} must be {spec.kind.__name__}"
            )
        numeric_value = float(value)
        if not isfinite(numeric_value):
            raise InvalidInstrumentConfiguration(
                f"Instrument {instrument_id!r} option {key!r} must be finite"
            )
        below_minimum = (
            numeric_value <= spec.minimum
            if spec.minimum_exclusive
            else numeric_value < spec.minimum
        ) if spec.minimum is not None else False
        if below_minimum:
            raise InvalidInstrumentConfiguration(
                f"Instrument {instrument_id!r} option {key!r} must be "
                f"{'greater than' if spec.minimum_exclusive else 'at least'} {spec.minimum}"
            )
        if spec.maximum is not None and numeric_value > spec.maximum:
            raise InvalidInstrumentConfiguration(
                f"Instrument {instrument_id!r} option {key!r} must be at most {spec.maximum}"
            )
        result[spec.argument] = value if spec.kind is int else float(value)
    return result


def _am2302(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.am2302 import AM2302Sensor

    return AM2302Sensor(
        instrument_id=instrument_id,
        **_take(options, instrument_id, {"gpio": _int("gpio_pin", 0, 27)}),
    )


def _bme280(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.bme280 import BME280Sensor

    return BME280Sensor(
        instrument_id=instrument_id,
        **_take(options, instrument_id, {"i2c_address": _int("address", 0, 127)}),
    )


def _sgp30(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.sgp30 import SGP30Sensor

    _take(options, instrument_id, {})
    return SGP30Sensor(instrument_id=instrument_id)


def _veml6075(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.uv_light import VEML6075Sensor

    _take(options, instrument_id, {})
    return VEML6075Sensor(instrument_id=instrument_id)


def _bh1750(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.uv_light import BH1750Sensor

    _take(options, instrument_id, {})
    return BH1750Sensor(instrument_id=instrument_id)


def _ds18b20(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.ds18b20 import DS18B20Sensor

    return DS18B20Sensor(
        instrument_id=instrument_id,
        **_take(options, instrument_id, {"index": _int("sensor_index", 0)}),
    )


def _as3935(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.as3935 import AS3935Sensor

    return AS3935Sensor(
        instrument_id=instrument_id,
        **_take(options, instrument_id, {"i2c_address": _int("address", 0, 127)}),
    )


def _anemometer(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.wind_rain import PulseAnemometer

    allowed = {
        "gpio": _int("gpio_pin", 0, 27),
        "meters_per_second_per_hz": _float("meters_per_second_per_hz", 0, minimum_exclusive=True),
        "gust_window_seconds": _int("gust_window_seconds", 1),
    }
    return PulseAnemometer(instrument_id=instrument_id, **_take(options, instrument_id, allowed))


def _rain_gauge(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.wind_rain import TippingBucketRainGauge

    allowed = {
        "gpio": _int("gpio_pin", 0, 27),
        "mm_per_tip": _float("mm_per_tip", 0, minimum_exclusive=True),
    }
    return TippingBucketRainGauge(instrument_id=instrument_id, **_take(options, instrument_id, allowed))


def _wind_vane(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.analog import AnalogWindVane

    kwargs = _take(
        options,
        instrument_id,
        {
            "adc_address": _int("adc_address", 0, 127),
            "channel": _int("channel", 0, 3),
        },
    )
    adc = factory.adc(kwargs.pop("adc_address", 0x48))
    return AnalogWindVane(adc, instrument_id=instrument_id, **kwargs)


def _soil_moisture(instrument_id: str, options: dict[str, Any], factory: InstrumentFactory) -> LocalInstrument:
    from data_acquisition.acquisition.sources.local.adapters.analog import AnalogSoilMoisture

    allowed = {
        "adc_address": _int("adc_address", 0, 127),
        "channel": _int("channel", 0, 3),
        "dry_voltage": _float("dry_voltage", 0, 4.096),
        "wet_voltage": _float("wet_voltage", 0, 4.096),
    }
    kwargs = _take(options, instrument_id, allowed)
    adc = factory.adc(kwargs.pop("adc_address", 0x48))
    return AnalogSoilMoisture(adc, instrument_id=instrument_id, **kwargs)


DEFAULT_BUILDERS: Mapping[str, Builder] = {
    "am2302": _am2302,
    "bme280": _bme280,
    "sgp30": _sgp30,
    "veml6075": _veml6075,
    "bh1750": _bh1750,
    "ds18b20": _ds18b20,
    "as3935": _as3935,
    "anemometer": _anemometer,
    "rain-gauge": _rain_gauge,
    "wind-vane": _wind_vane,
    "soil-moisture": _soil_moisture,
}
