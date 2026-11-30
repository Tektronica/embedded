from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from weather_station.shared.contracts import MeasurementReader, RegisteredSensor
from weather_station.shared.registry import get_sensor_definition


@dataclass(frozen=True)
class SensorHealth:
    sensor_id: str
    sensor_type: str
    label: str
    source: str
    device_id: str
    location_id: str
    status: str
    latest_reading_at: datetime | None
    device_last_seen_at: datetime | None


class SensorHealthAssembler:
    def __init__(self, reader: MeasurementReader, stale_after: timedelta) -> None:
        self._reader = reader
        self._stale_after = stale_after

    def assemble(self, now: datetime | None = None) -> tuple[SensorHealth, ...]:
        current_time = now or datetime.now(timezone.utc)
        latest_by_sensor: dict[str, datetime] = {}
        for item in self._reader.latest():
            sensor_id = item.measurement.sensor_id
            observed_at = item.measurement.observed_at
            if sensor_id not in latest_by_sensor or observed_at > latest_by_sensor[sensor_id]:
                latest_by_sensor[sensor_id] = observed_at

        sensors = self._reader.registered_sensors()
        return tuple(
            _health_row(sensor, latest_by_sensor.get(sensor.sensor_id), current_time, self._stale_after)
            for sensor in sorted(sensors, key=lambda item: (item.location_id, item.sensor_type, item.sensor_id))
        )


def _health_row(
    sensor: RegisteredSensor,
    latest_at: datetime | None,
    now: datetime,
    stale_after: timedelta,
) -> SensorHealth:
    if not sensor.device_enabled:
        status = "Disabled"
    elif latest_at is None:
        status = "No data"
    elif now - latest_at > stale_after:
        status = "Stale"
    else:
        status = "Reporting"
    return SensorHealth(
        sensor_id=sensor.sensor_id,
        sensor_type=sensor.sensor_type,
        source=sensor.source,
        device_id=sensor.device_id,
        location_id=sensor.location_id,
        label=get_sensor_definition(sensor.sensor_type).label,
        status=status,
        latest_reading_at=latest_at.astimezone() if latest_at is not None else None,
        device_last_seen_at=(
            sensor.device_last_seen_at.astimezone()
            if sensor.device_last_seen_at is not None
            else None
        ),
    )
