from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.records import DeviceInfo


@dataclass(frozen=True)
class DeviceHealth:
    record: DeviceInfo
    status: str


class DeviceHealthAssembler:
    def __init__(self, reader: RecordReader, stale_after: timedelta) -> None:
        self._reader = reader
        self._stale_after = stale_after

    def assemble(self, now: datetime | None = None) -> tuple[DeviceHealth, ...]:
        current_time = now or datetime.now(timezone.utc)
        devices = sorted(
            self._reader.devices(),
            key=lambda item: (item.location_id, item.device_type, item.device_id),
        )
        return tuple(
            DeviceHealth(device, _status(device, current_time, self._stale_after))
            for device in devices
        )


def _status(device: DeviceInfo, now: datetime, stale_after: timedelta) -> str:
    if not device.enabled:
        return "Disabled"
    if device.last_observed_at is None:
        return "No observations"
    if now - device.last_observed_at > stale_after:
        return "Stale"
    return "Reporting"
