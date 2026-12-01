from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from data_acquisition.notifications.alarm_rules import AlarmRule
from data_acquisition.notifications.alarm_state import AlarmState
from data_acquisition.notifications.contracts import Notification
from data_acquisition.shared.records import StreamDefinition
from data_acquisition.shared.units import (
    CELSIUS,
    TEMPERATURE_QUANTITY_KIND,
    UnitSystem,
    celsius_to_fahrenheit,
    format_stream_value,
)

ABOVE = "above"
BELOW = "below"


class ThresholdEventKind(StrEnum):
    ABOVE = "above"
    BELOW = "below"
    BACK_BELOW = "back below"
    BACK_ABOVE = "back above"


class FreshnessEventKind(StrEnum):
    STALE = "stale"
    REPORTING = "reporting"


@dataclass(frozen=True)
class AlarmReading:
    """The compared value is displayed in the stream's configured unit."""

    stream: StreamDefinition
    value: float
    observed_at: datetime


@dataclass(frozen=True)
class InstrumentSnapshot:
    last_observed_at: datetime
    readings: Mapping[str, AlarmReading]


@dataclass(frozen=True)
class ThresholdEvent:
    kind: ThresholdEventKind
    instrument_id: str
    limit: float
    reading: AlarmReading


@dataclass(frozen=True)
class FreshnessEvent:
    kind: FreshnessEventKind
    instrument_id: str
    last_observed_at: datetime | None


AlarmEvent = ThresholdEvent | FreshnessEvent


def evaluate_alarms(
    rules: Sequence[AlarmRule],
    snapshots: Mapping[str, InstrumentSnapshot],
    previous: AlarmState,
    now: datetime,
    stale_after: timedelta,
    monitored_instruments: Sequence[str] | None = None,
) -> tuple[AlarmState, list[AlarmEvent]]:
    events: list[AlarmEvent] = []
    stale_instruments: set[str] = set()
    instruments = (
        monitored_instruments
        if monitored_instruments is not None
        else {rule.instrument_id for rule in rules}
    )
    for instrument_id in sorted(instruments):
        snapshot = snapshots.get(instrument_id)
        is_stale = snapshot is None or now - snapshot.last_observed_at > stale_after
        was_stale = instrument_id in previous.stale
        last_observed_at = snapshot.last_observed_at if snapshot else None
        if is_stale:
            stale_instruments.add(instrument_id)
        if is_stale and not was_stale:
            events.append(
                FreshnessEvent(FreshnessEventKind.STALE, instrument_id, last_observed_at)
            )
        if was_stale and not is_stale:
            events.append(
                FreshnessEvent(FreshnessEventKind.REPORTING, instrument_id, last_observed_at)
            )

    thresholds: dict[str, frozenset[str]] = {}
    for rule in rules:
        before = previous.thresholds.get(rule.key, frozenset())
        reading = _fresh_reading(rule, snapshots, stale_instruments)
        after = before if reading is None else _next_sides(rule, before, reading.value)
        if reading is not None:
            events.extend(_threshold_events(rule, before, after, reading))
        if after:
            thresholds[rule.key] = after
    return AlarmState(thresholds, frozenset(stale_instruments)), events


def format_notification(
    events: Sequence[AlarmEvent],
    now: datetime,
    units: UnitSystem,
    instrument_labels: Mapping[str, str] | None = None,
) -> Notification:
    subject = "Data acquisition platform alarm"
    if len(events) > 1:
        subject = f"{subject}: {len(events)} events"
    labels = instrument_labels or {}
    body = "\n".join(
        _format_event(
            event,
            now,
            units,
            labels.get(event.instrument_id, event.instrument_id),
        )
        for event in events
    )
    return Notification(subject=subject, body=f"{body}\n")


def _fresh_reading(
    rule: AlarmRule,
    snapshots: Mapping[str, InstrumentSnapshot],
    stale_instruments: set[str],
) -> AlarmReading | None:
    snapshot = snapshots.get(rule.instrument_id)
    if snapshot is None or rule.instrument_id in stale_instruments:
        return None
    return snapshot.readings.get(rule.stream_key)


def _next_sides(rule: AlarmRule, before: frozenset[str], value: float) -> frozenset[str]:
    sides = set(before)
    if rule.above is not None:
        if value > rule.above:
            sides.add(ABOVE)
        elif value < rule.above - rule.hysteresis:
            sides.discard(ABOVE)
    if rule.below is not None:
        if value < rule.below:
            sides.add(BELOW)
        elif value > rule.below + rule.hysteresis:
            sides.discard(BELOW)
    return frozenset(sides)


def _threshold_events(
    rule: AlarmRule,
    before: frozenset[str],
    after: frozenset[str],
    reading: AlarmReading,
) -> list[ThresholdEvent]:
    events: list[ThresholdEvent] = []
    if rule.above is not None:
        if ABOVE in after and ABOVE not in before:
            events.append(
                ThresholdEvent(
                    ThresholdEventKind.ABOVE, rule.instrument_id, rule.above, reading
                )
            )
        if ABOVE in before and ABOVE not in after:
            clear_limit = rule.above - rule.hysteresis
            events.append(
                ThresholdEvent(
                    ThresholdEventKind.BACK_BELOW,
                    rule.instrument_id,
                    clear_limit,
                    reading,
                )
            )
    if rule.below is not None:
        if BELOW in after and BELOW not in before:
            events.append(
                ThresholdEvent(
                    ThresholdEventKind.BELOW, rule.instrument_id, rule.below, reading
                )
            )
        if BELOW in before and BELOW not in after:
            clear_limit = rule.below + rule.hysteresis
            events.append(
                ThresholdEvent(
                    ThresholdEventKind.BACK_ABOVE,
                    rule.instrument_id,
                    clear_limit,
                    reading,
                )
            )
    return events


def _format_event(
    event: AlarmEvent, now: datetime, units: UnitSystem, instrument_label: str
) -> str:
    if isinstance(event, ThresholdEvent):
        reading = event.reading
        stream = reading.stream
        label = stream.metadata.get("label")
        stream_label = label if isinstance(label, str) else stream.stream_key
        limit = format_stream_value(
            stream, units, _value_for_display(stream, units, event.limit)
        )
        value = format_stream_value(
            stream, units, _value_for_display(stream, units, reading.value)
        )
        return (
            f"{instrument_label} {stream_label.lower()} {event.kind.value} {limit}: "
            f"now {value} ({_format_time(reading.observed_at, now)})"
        )
    if event.kind is FreshnessEventKind.STALE:
        if event.last_observed_at is None:
            return f"{instrument_label} stale: no observations yet"
        return (
            f"{instrument_label} stale: no observation since "
            f"{_format_time(event.last_observed_at, now)}"
        )
    if event.last_observed_at is None:
        return f"{instrument_label} reporting again"
    return (
        f"{instrument_label} reporting again: last observation "
        f"{_format_time(event.last_observed_at, now)}"
    )


def _format_time(moment: datetime, now: datetime) -> str:
    return f"{moment.astimezone(now.tzinfo):%Y-%m-%d %H:%M %Z}"


def _value_for_display(stream: StreamDefinition, units: UnitSystem, value: float) -> float:
    if (
        stream.metadata.get("quantity_kind_uri") == TEMPERATURE_QUANTITY_KIND
        and units.key == "fahrenheit"
    ):
        return celsius_to_fahrenheit(value)
    return value
