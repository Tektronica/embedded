from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from data_acquisition.notifications.contracts import Notification
from data_acquisition.shared.contracts import MeasurementReader
from data_acquisition.shared.registry import PropertyDefinition, get_property_definition, get_sensor_definition
from data_acquisition.shared.units import UnitSystem, format_property_range, format_property_value

DIGEST_WINDOW = timedelta(hours=24)
DAILY_TABLE_DAYS = 7
YESTERDAY_TOLERANCE = timedelta(minutes=30)
SERIES_LIMIT = 50_000


@dataclass(frozen=True)
class Reading:
    observed_at: datetime
    value: float


@dataclass(frozen=True)
class DailyRange:
    day: date
    high: float
    low: float


@dataclass(frozen=True)
class PropertySummary:
    property: PropertyDefinition
    label: str
    unit: str
    latest: float
    observed_at: datetime
    minimum: float
    maximum: float
    change_since_yesterday: float | None
    daily_ranges: tuple[DailyRange, ...]


class DigestBuilder:
    """Builds one summary per sensor: latest reading, 24 hour stats, change since yesterday, and daily highs and lows."""

    def __init__(self, reader: MeasurementReader, units: UnitSystem) -> None:
        self._reader = reader
        self._units = units

    def build(self, now: datetime) -> Notification:
        sections: list[str] = []
        for sensor in self._reader.registered_sensors():
            if not sensor.device_enabled:
                continue
            summaries = self._summaries(sensor.sensor_id, sensor.sensor_type, now)
            label = get_sensor_definition(sensor.sensor_type).label
            sections.append(
                _format_section(sensor.sensor_id, label, sensor.location_id, summaries, self._units)
            )
        body = "\n\n".join(sections) if sections else "No sensors have reported yet."
        return Notification(
            subject=f"Data acquisition platform summary for {now:%Y-%m-%d}",
            body=f"Readings for the 24 hours ending {now:%Y-%m-%d %H:%M %Z}.\n\n{body}\n",
        )

    def _summaries(self, sensor_id: str, sensor_type: str, now: datetime) -> list[PropertySummary]:
        table_start = _table_start(now)
        window_start = now.astimezone(timezone.utc) - DIGEST_WINDOW
        summaries: list[PropertySummary] = []
        for stored in self._reader.latest_for_sensor(sensor_id):
            prop = get_property_definition(sensor_type, stored.measurement.property_id)
            history = [
                Reading(item.measurement.observed_at, self._units.value(prop, item.measurement.value))
                for item in self._reader.series(sensor_id, prop.property_id, table_start, SERIES_LIMIT)
            ]
            latest = Reading(
                stored.measurement.observed_at, self._units.value(prop, stored.measurement.value)
            )
            last_day = [item.value for item in history if item.observed_at >= window_start]
            summaries.append(
                PropertySummary(
                    property=prop,
                    label=prop.label,
                    unit=self._units.unit(prop),
                    latest=latest.value,
                    observed_at=latest.observed_at.astimezone(now.tzinfo),
                    minimum=min(last_day, default=latest.value),
                    maximum=max(last_day, default=latest.value),
                    change_since_yesterday=_change_since_yesterday(latest, history),
                    daily_ranges=_daily_ranges(history, now),
                )
            )
        return summaries


def _table_start(now: datetime) -> datetime:
    first_day = now.date() - timedelta(days=DAILY_TABLE_DAYS - 1)
    return datetime.combine(first_day, time.min, tzinfo=now.tzinfo)


def _change_since_yesterday(latest: Reading, history: list[Reading]) -> float | None:
    target = latest.observed_at.astimezone(timezone.utc) - DIGEST_WINDOW
    nearby = [item for item in history if abs(item.observed_at - target) <= YESTERDAY_TOLERANCE]
    if not nearby:
        return None
    closest = min(nearby, key=lambda item: abs(item.observed_at - target))
    return latest.value - closest.value


def _daily_ranges(history: list[Reading], now: datetime) -> tuple[DailyRange, ...]:
    values_by_day: dict[date, list[float]] = {}
    for item in history:
        day = item.observed_at.astimezone(now.tzinfo).date()
        values_by_day.setdefault(day, []).append(item.value)
    return tuple(
        DailyRange(day, high=max(values), low=min(values))
        for day, values in sorted(values_by_day.items())
    )


def _format_section(
    sensor_id: str,
    label: str,
    location_id: str,
    summaries: list[PropertySummary],
    units: UnitSystem,
) -> str:
    if not summaries:
        return f"{label} ({sensor_id}; location: {location_id})\n  No readings yet."
    lines = [f"{label} ({sensor_id}; location: {location_id})"]
    for item in summaries:
        lines.extend(_format_property(item, units))
    return "\n".join(lines)


def _format_property(item: PropertySummary, units: UnitSystem) -> list[str]:
    latest = format_property_value(item.property, units, item.latest)
    last_day = format_property_range(item.property, units, item.minimum, item.maximum)
    lines = [
        "",
        item.label,
        f"Latest: {latest} at "
        f"{item.observed_at:%Y-%m-%d %H:%M %Z}",
        f"24 h (min/max): {last_day}",
    ]

    if item.change_since_yesterday is not None:
        change = format_property_value(item.property, units, item.change_since_yesterday, delta=True)
        if item.unit == "%":
            change = f"{item.change_since_yesterday:+.1f} percentage points"
        lines.append(f"Since yesterday: {change}")

    if item.daily_ranges:
        lines.extend(["", "Daily (min/max)"])
        for daily in item.daily_ranges:
            daily_range = format_property_range(item.property, units, daily.low, daily.high)
            lines.append(f"{daily.day:%Y-%m-%d}: {daily_range}")

    return lines
