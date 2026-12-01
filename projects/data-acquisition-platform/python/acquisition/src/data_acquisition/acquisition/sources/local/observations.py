from datetime import datetime, timezone

from data_acquisition.acquisition.catalog import get_stream_profile
from data_acquisition.shared.errors import InvalidStreamUnit
from data_acquisition.shared.records import ObservationRecord


def make_observation(
    instrument_id: str,
    instrument_type: str,
    stream_key: str,
    value: float,
    unit: str,
    observed_at: datetime | None = None,
    uncertainty: float | None = None,
    quality: str = "valid",
) -> ObservationRecord:
    definition = get_stream_profile(instrument_type, stream_key)
    if unit != definition.si_unit:
        raise InvalidStreamUnit(
            f"Stream {stream_key!r} requires unit {definition.si_unit!r}"
        )
    return ObservationRecord(
        instrument_id=instrument_id,
        stream_key=definition.key,
        observed_at=observed_at or datetime.now(timezone.utc),
        value=value,
        quality=quality,
        uncertainty=uncertainty,
    )
