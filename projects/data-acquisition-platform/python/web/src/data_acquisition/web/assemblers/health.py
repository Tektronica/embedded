from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.records import InstrumentInfo
from data_acquisition.web.assemblers.status import (
    OperationalStatus,
    operational_status,
    status_badge_class,
)


@dataclass(frozen=True)
class InstrumentHealth:
    record: InstrumentInfo
    status: OperationalStatus
    status_class: str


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
        result: list[InstrumentHealth] = []
        for instrument in instruments:
            status = operational_status(
                instrument.enabled,
                instrument.last_observed_at,
                current_time,
                self._stale_after,
            )
            result.append(
                InstrumentHealth(instrument, status, status_badge_class(status))
            )
        return tuple(result)
