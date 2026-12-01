from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from data_acquisition.notifications.contracts import Notification
from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.records import InstrumentInfo, ObservationRecord, StreamDefinition
from data_acquisition.shared.units import (
    UnitSystem,
    format_stream_range,
    format_stream_value,
)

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
class StreamSummary:
    stream: StreamDefinition
    label: str
    unit: str
    latest: float
    observed_at: datetime
    minimum: float
    maximum: float
    change_since_yesterday: float | None
    daily_ranges: tuple[DailyRange, ...]


class DigestBuilder:
    """Builds one summary per instrument from persisted observation streams."""

    def __init__(self, reader: RecordReader, units: UnitSystem) -> None:
        self._reader = reader
        self._units = units

    def build(self, now: datetime) -> Notification:
        sections: list[str] = []
        for instrument in self._reader.instruments():
            if not instrument.enabled:
                continue
            summaries = self._summaries(instrument, now)
            label = instrument.display_name or instrument.instrument_id
            sections.append(
                _format_section(
                    instrument.instrument_id,
                    label,
                    instrument.location_id,
                    summaries,
                    self._units,
                )
            )
        body = "\n\n".join(sections) if sections else "No instruments have reported yet."
        return Notification(
            subject=f"Data acquisition platform summary for {now:%Y-%m-%d}",
            body=f"Observations for the 24 hours ending {now:%Y-%m-%d %H:%M %Z}.\n\n{body}\n",
        )

    def _summaries(self, instrument: InstrumentInfo, now: datetime) -> list[StreamSummary]:
        table_start = _table_start(now)
        window_start = now.astimezone(timezone.utc) - DIGEST_WINDOW
        summaries: list[StreamSummary] = []
        for stream in self._reader.streams(instrument.instrument_id):
            records = self._reader.observations(
                instrument.instrument_id,
                stream.stream_key,
                limit=SERIES_LIMIT,
            )
            history = [
                Reading(
                    record.observed_at,
                    self._units.value(stream, float(record.value)),
                )
                for record in records
                if _is_number(record)
            ]
            if not history:
                continue
            latest = history[-1]
            table_history = [
                item for item in history if item.observed_at.astimezone(now.tzinfo) >= table_start
            ]
            last_day = [item.value for item in history if item.observed_at >= window_start]
            label = stream.metadata.get("label")
            summaries.append(
                StreamSummary(
                    stream=stream,
                    label=label if isinstance(label, str) else stream.stream_key,
                    unit=self._units.unit(stream),
                    latest=latest.value,
                    observed_at=latest.observed_at.astimezone(now.tzinfo),
                    minimum=min(last_day, default=latest.value),
                    maximum=max(last_day, default=latest.value),
                    change_since_yesterday=_change_since_yesterday(latest, history),
                    daily_ranges=_daily_ranges(table_history, now),
                )
            )
        return summaries


def _is_number(observation: ObservationRecord) -> bool:
    return isinstance(observation.value, (int, float)) and not isinstance(
        observation.value, bool
    )


def _table_start(now: datetime) -> datetime:
    first_day = now.date() - timedelta(days=DAILY_TABLE_DAYS - 1)
    return datetime.combine(first_day, time.min, tzinfo=now.tzinfo)


def _change_since_yesterday(latest: Reading, history: list[Reading]) -> float | None:
    target = latest.observed_at.astimezone(timezone.utc) - DIGEST_WINDOW
    nearby = [
        item
        for item in history
        if abs(item.observed_at.astimezone(timezone.utc) - target) <= YESTERDAY_TOLERANCE
    ]
    if not nearby:
        return None
    closest = min(
        nearby,
        key=lambda item: abs(item.observed_at.astimezone(timezone.utc) - target),
    )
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
    instrument_id: str,
    label: str,
    location_id: str,
    summaries: list[StreamSummary],
    units: UnitSystem,
) -> str:
    if not summaries:
        return f"{label} ({instrument_id}; location: {location_id})\n  No observations yet."
    lines = [f"{label} ({instrument_id}; location: {location_id})"]
    for item in summaries:
        lines.extend(_format_stream(item, units))
    return "\n".join(lines)


def _format_stream(item: StreamSummary, units: UnitSystem) -> list[str]:
    latest = format_stream_value(item.stream, units, item.latest)
    last_day = format_stream_range(item.stream, units, item.minimum, item.maximum)
    lines = [
        "",
        item.label,
        f"Latest: {latest} at {item.observed_at:%Y-%m-%d %H:%M %Z}",
        f"24 h (min/max): {last_day}",
    ]

    if item.change_since_yesterday is not None:
        change = format_stream_value(
            item.stream, units, item.change_since_yesterday, delta=True
        )
        if item.unit == "%":
            change = f"{item.change_since_yesterday:+.1f} percentage points"
        lines.append(f"Since yesterday: {change}")

    if item.daily_ranges:
        lines.extend(["", "Daily (min/max)"])
        for daily in item.daily_ranges:
            daily_range = format_stream_range(
                item.stream, units, daily.low, daily.high
            )
            lines.append(f"{daily.day:%Y-%m-%d}: {daily_range}")
    return lines
