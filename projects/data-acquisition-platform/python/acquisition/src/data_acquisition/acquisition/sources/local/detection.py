import logging
from dataclasses import dataclass

from data_acquisition.acquisition.config import LocalInstrumentConfig
from data_acquisition.acquisition.sources.local.contracts import LocalInstrument
from data_acquisition.acquisition.sources.local.factory import InstrumentFactory
from data_acquisition.acquisition.errors import InvalidInstrumentConfiguration, InstrumentUnavailable
from data_acquisition.shared.records import ObservationRecord


@dataclass(frozen=True)
class DetectedInstrument:
    instrument: LocalInstrument
    first_reading: list[ObservationRecord]
    location_id: str | None = None
    display_name: str | None = None


class InstrumentDetector:
    """Builds each configured instrument and keeps only the ones that answer a first read.

    An instrument that isn't connected or can't be read gets logged and is left out. A
    configuration mistake, such as an unknown adapter or option, still raises.
    """

    def __init__(self, factory: InstrumentFactory) -> None:
        self._factory = factory

    def detect(self, configs: list[LocalInstrumentConfig]) -> list[DetectedInstrument]:
        detected: list[DetectedInstrument] = []
        for config in configs:
            instrument: LocalInstrument | None = None
            try:
                instrument = self._factory.build(config)
                if instrument.instrument_type != config.instrument_type:
                    _close_quietly(instrument)
                    raise InvalidInstrumentConfiguration(
                        f"Instrument {config.instrument_id!r} adapter {config.adapter!r} "
                        f"produces type {instrument.instrument_type!r}, not "
                        f"{config.instrument_type!r}"
                    )
                detected.append(
                    DetectedInstrument(
                        instrument,
                        instrument.read(),
                        config.location_id,
                        config.display_name,
                    )
                )
                logging.info(
                    "Detected %s (%s)", config.instrument_id, config.adapter
                )
            except InvalidInstrumentConfiguration:
                raise
            except (InstrumentUnavailable, OSError, RuntimeError) as error:
                logging.warning(
                    "Not detected: %s (%s): %s",
                    config.instrument_id,
                    config.adapter,
                    error,
                )
                if instrument is not None:
                    _close_quietly(instrument)
        return detected


def _close_quietly(instrument: LocalInstrument) -> None:
    try:
        instrument.close()
    except Exception:
        logging.exception("Closing %s failed", instrument.instrument_id)
