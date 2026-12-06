import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.records import (
    ArtifactRecord,
    EventRecord,
    InstrumentInfo,
    NodeInfo,
    StreamDefinition,
)
from data_acquisition.shared.units import CELSIUS, UnitSystem
from data_acquisition.web.assemblers.status import (
    OperationalStatus,
    operational_status,
    status_badge_class,
)


@dataclass(frozen=True)
class OverviewNode:
    record: NodeInfo
    status: OperationalStatus
    status_class: str
    last_seen_at: datetime | None


@dataclass(frozen=True)
class OverviewReading:
    label: str
    display_value: str | None
    unit: str
    observed_at: datetime | None


@dataclass(frozen=True)
class OverviewInstrument:
    record: InstrumentInfo
    label: str
    node_label: str
    status: OperationalStatus
    status_class: str
    latest_readings: tuple[OverviewReading, ...]


@dataclass(frozen=True)
class EventEntry:
    record: EventRecord
    instrument_label: str
    source_id: str | None
    payload: str


@dataclass(frozen=True)
class ArtifactEntry:
    record: ArtifactRecord
    instrument_label: str
    source_id: str | None


@dataclass(frozen=True)
class OverviewView:
    node_count: int
    instrument_count: int
    stream_count: int
    nodes: tuple[NodeInfo, ...]
    node_cards: tuple[OverviewNode, ...]
    instruments: tuple[OverviewInstrument, ...]
    streams: tuple[StreamDefinition, ...]
    events: tuple[EventEntry, ...]
    artifacts: tuple[ArtifactEntry, ...]


class OverviewAssembler:
    def __init__(self, reader: RecordReader, stale_after: timedelta) -> None:
        self._reader = reader
        self._stale_after = stale_after

    def assemble(
        self, now: datetime | None = None, units: UnitSystem = CELSIUS
    ) -> OverviewView:
        current_time = now or datetime.now(timezone.utc)
        nodes = self._reader.nodes()
        instruments = self._reader.instruments()
        streams = self._reader.streams()
        streams_by_instrument: dict[str, list[StreamDefinition]] = {}
        for stream in streams:
            streams_by_instrument.setdefault(stream.instrument_id, []).append(stream)
        node_labels = {
            node.node_id: node.display_name or node.node_id for node in nodes
        }
        labels = {
            instrument.instrument_id: instrument.display_name or instrument.instrument_id
            for instrument in instruments
        }
        node_cards = tuple(
            _overview_node(node, instruments, current_time, self._stale_after)
            for node in nodes
        )
        overview_instruments_list: list[OverviewInstrument] = []
        for instrument in instruments:
            status = operational_status(
                instrument.enabled,
                instrument.last_observed_at,
                current_time,
                self._stale_after,
            )
            overview_instruments_list.append(
                OverviewInstrument(
                    record=instrument,
                    label=labels[instrument.instrument_id],
                    node_label=node_labels.get(instrument.node_id, instrument.node_id),
                    status=status,
                    status_class=status_badge_class(status),
                    latest_readings=_latest_readings(
                        self._reader,
                        instrument,
                        streams_by_instrument.get(instrument.instrument_id, []),
                        units,
                    ),
                )
            )
        events = tuple(
            EventEntry(
                record=item,
                instrument_label=(
                    labels.get(item.instrument_id, item.instrument_id)
                    if item.instrument_id
                    else node_labels.get(item.node_id or "", item.node_id or "Platform")
                ),
                source_id=item.instrument_id or item.node_id,
                payload=_format_json(item.payload),
            )
            for item in self._reader.events(limit=8)
        )
        artifacts = tuple(
            ArtifactEntry(
                record=item,
                instrument_label=(
                    labels.get(item.instrument_id, item.instrument_id)
                    if item.instrument_id
                    else node_labels.get(item.node_id or "", item.node_id or "Platform")
                ),
                source_id=item.instrument_id or item.node_id,
            )
            for item in self._reader.artifacts(limit=8)
        )
        return OverviewView(
            node_count=len(nodes),
            instrument_count=len(instruments),
            stream_count=len(streams),
            nodes=tuple(nodes),
            node_cards=node_cards,
            instruments=tuple(overview_instruments_list),
            streams=tuple(streams),
            events=events,
            artifacts=artifacts,
        )


def _overview_node(
    node: NodeInfo,
    instruments: list[InstrumentInfo],
    now: datetime,
    stale_after: timedelta,
) -> OverviewNode:
    last_seen_at = node.last_contact_at
    if node.source == "local":
        last_seen_at = max(
            (
                instrument.last_observed_at
                for instrument in instruments
                if instrument.node_id == node.node_id
                and instrument.last_observed_at is not None
            ),
            default=None,
        )
    status = operational_status(node.enabled, last_seen_at, now, stale_after)
    return OverviewNode(
        record=node,
        status=status,
        status_class=status_badge_class(status),
        last_seen_at=last_seen_at,
    )


def _format_json(value: object) -> str:
    rendered = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return rendered if len(rendered) <= 160 else f"{rendered[:157]}..."


def _latest_readings(
    reader: RecordReader,
    instrument: InstrumentInfo,
    streams: list[StreamDefinition],
    units: UnitSystem,
) -> tuple[OverviewReading, ...]:
    readings: list[OverviewReading] = []
    for stream in streams:
        observations = reader.observations(
            instrument.instrument_id, stream.stream_key, limit=1
        )
        observation = observations[-1] if observations else None
        display_value: str | None = None
        unit = ""
        if observation is not None:
            value = observation.value
            if (
                stream.value_type == "number"
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ):
                display_value = f"{units.value(stream, float(value)):.1f}"
                unit = units.unit(stream)
            elif isinstance(value, str):
                display_value = value
            elif isinstance(value, bool):
                display_value = str(value).lower()
            else:
                display_value = _format_json(value)
        label = stream.metadata.get("label")
        readings.append(
            OverviewReading(
                label=label if isinstance(label, str) else stream.stream_key,
                display_value=display_value,
                unit=unit,
                observed_at=observation.observed_at if observation is not None else None,
            )
        )
    return tuple(readings)
