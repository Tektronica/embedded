from typing import Protocol

from data_acquisition.shared.records import ObservationRecord


class LocalInstrument(Protocol):
    instrument_id: str
    instrument_type: str

    def read(self) -> list[ObservationRecord]: ...
    def close(self) -> None: ...
