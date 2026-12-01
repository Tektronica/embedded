from dataclasses import dataclass, field
from typing import Any

from data_acquisition.acquisition.errors import InvalidInstrumentConfiguration


@dataclass(frozen=True)
class LocalInstrumentConfig:
    instrument_id: str
    instrument_type: str
    adapter: str
    options: dict[str, Any] = field(default_factory=dict)
    location_id: str | None = None
    display_name: str | None = None


def parse_local_instruments(entries: Any) -> list[LocalInstrumentConfig]:
    if not isinstance(entries, list):
        raise InvalidInstrumentConfiguration(
            "Config key 'acquisition.local_instruments' must be an array of objects"
        )

    configs: list[LocalInstrumentConfig] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise InvalidInstrumentConfiguration(
                "Each entry in 'acquisition.local_instruments' must be a JSON object"
            )
        options = dict(entry)
        instrument_id = options.pop("instrument_id", None)
        if (
            not isinstance(instrument_id, str)
            or not instrument_id
            or len(instrument_id) > 128
            or instrument_id != instrument_id.strip()
        ):
            raise InvalidInstrumentConfiguration(
                f"Instrument entry {entry!r} needs a non-empty instrument_id"
            )
        instrument_type = options.pop("instrument_type", None)
        if (
            not isinstance(instrument_type, str)
            or not 1 <= len(instrument_type) <= 64
            or instrument_type != instrument_type.strip()
        ):
            raise InvalidInstrumentConfiguration(
                f"Instrument {instrument_id!r} needs an instrument_type of 1 to 64 "
                "characters with no surrounding whitespace"
            )
        adapter = options.pop("adapter", None)
        if (
            not isinstance(adapter, str)
            or not 1 <= len(adapter) <= 64
            or adapter != adapter.strip()
        ):
            raise InvalidInstrumentConfiguration(
                f"Instrument {instrument_id!r} needs an adapter name of 1 to 64 "
                "characters with no surrounding whitespace"
            )
        location_id = options.pop("location_id", None)
        display_name = options.pop("display_name", None)
        if location_id is not None and (
            not isinstance(location_id, str)
            or not location_id
            or len(location_id) > 128
            or location_id != location_id.strip()
        ):
            raise InvalidInstrumentConfiguration(
                f"Instrument {instrument_id!r} location_id must be 1 to 128 characters "
                "with no surrounding whitespace"
            )
        if display_name is not None and (
            not isinstance(display_name, str)
            or not display_name
            or len(display_name) > 128
            or display_name != display_name.strip()
        ):
            raise InvalidInstrumentConfiguration(
                f"Instrument {instrument_id!r} name must be 1 to 128 characters "
                "with no surrounding whitespace"
            )
        configs.append(
            LocalInstrumentConfig(
                instrument_id,
                instrument_type,
                adapter,
                options,
                location_id,
                display_name,
            )
        )

    ids = [config.instrument_id for config in configs]
    if len(ids) != len(set(ids)):
        raise InvalidInstrumentConfiguration("Instrument IDs in the configuration must be unique")
    return configs
