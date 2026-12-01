from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.records import InstrumentInfo


@dataclass(frozen=True)
class InstrumentHealth:
    record: InstrumentInfo
    status: str


class InstrumentHealthAssembler:
    def __init__(self, reader: RecordReader, stale_after: timedelta) -> None:
        self._reader = reader
        self._stale_after = stale_after

    def assemble(self, now: datetime | None = None) -> tuple[InstrumentHealth, ...]:
        current_time = now or datetime.now(timezone.utc)
        instruments = sorted(
            self._reader.instruments(),
            key=lambda item: (item.location_id, item.instrument_type, item.instrument_id),
        )
        return tuple(
            InstrumentHealth(instrument, _status(instrument, current_time, self._stale_after))
            for instrument in instruments
        )


def _status(instrument: InstrumentInfo, now: datetime, stale_after: timedelta) -> str:
    if not instrument.enabled:
        return "Disabled"
    if instrument.last_observed_at is None:
        return "No observations"
    if now - instrument.last_observed_at > stale_after:
        return "Stale"
    return "Reporting"
