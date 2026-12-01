import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.records import (
    ArtifactRecord,
    DeviceInfo,
    EventRecord,
    NodeInfo,
    ObservationRecord,
)


@dataclass(frozen=True)
class OverviewDevice:
    record: DeviceInfo
    label: str
    node_label: str
    status: str


@dataclass(frozen=True)
class ObservationEntry:
    record: ObservationRecord
    device_label: str
    unit: str
    value: str


@dataclass(frozen=True)
class EventEntry:
    record: EventRecord
    device_label: str
    source_id: str | None
    payload: str


@dataclass(frozen=True)
class ArtifactEntry:
    record: ArtifactRecord
    device_label: str
    source_id: str | None


@dataclass(frozen=True)
class OverviewView:
    node_count: int
    device_count: int
    stream_count: int
    nodes: tuple[NodeInfo, ...]
    devices: tuple[OverviewDevice, ...]
    observations: tuple[ObservationEntry, ...]
    events: tuple[EventEntry, ...]
    artifacts: tuple[ArtifactEntry, ...]


class OverviewAssembler:
    def __init__(self, reader: RecordReader, stale_after: timedelta) -> None:
        self._reader = reader
        self._stale_after = stale_after

    def assemble(self, now: datetime | None = None) -> OverviewView:
        current_time = now or datetime.now(timezone.utc)
        nodes = self._reader.nodes()
        devices = self._reader.devices()
        streams = self._reader.streams()
        node_labels = {
            node.node_id: node.display_name or node.node_id for node in nodes
        }
        labels = {
            device.device_id: device.display_name or device.device_id
            for device in devices
        }
        overview_devices = tuple(
            OverviewDevice(
                record=device,
                label=labels[device.device_id],
                node_label=node_labels.get(device.node_id, device.node_id),
                status=_device_status(device, current_time, self._stale_after),
            )
            for device in devices
        )
        units = {
            (stream.device_id, stream.stream_key): stream.unit
            for stream in streams
        }
        observations = tuple(
            ObservationEntry(
                record=item,
                device_label=labels.get(item.device_id, item.device_id),
                unit=units.get((item.device_id, item.stream_key), ""),
                value=_format_value(item.value),
            )
            for item in self._reader.recent_observations(limit=12)
        )
        events = tuple(
            EventEntry(
                record=item,
                device_label=(
                    labels.get(item.device_id, item.device_id)
                    if item.device_id
                    else node_labels.get(item.node_id or "", item.node_id or "Platform")
                ),
                source_id=item.device_id or item.node_id,
                payload=_format_json(item.payload),
            )
            for item in self._reader.events(limit=8)
        )
        artifacts = tuple(
            ArtifactEntry(
                record=item,
                device_label=(
                    labels.get(item.device_id, item.device_id)
                    if item.device_id
                    else node_labels.get(item.node_id or "", item.node_id or "Platform")
                ),
                source_id=item.device_id or item.node_id,
            )
            for item in self._reader.artifacts(limit=8)
        )
        return OverviewView(
            node_count=len(nodes),
            device_count=len(devices),
            stream_count=len(streams),
            nodes=tuple(nodes),
            devices=overview_devices,
            observations=observations,
            events=events,
            artifacts=artifacts,
        )


def _device_status(device: DeviceInfo, now: datetime, stale_after: timedelta) -> str:
    if not device.enabled:
        return "Disabled"
    if device.last_observed_at is None:
        return "No observations"
    if now - device.last_observed_at > stale_after:
        return "Stale"
    return "Reporting"


def _format_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return f"{value:g}" if isinstance(value, float) else str(value)
    if isinstance(value, str):
        return value
    return _format_json(value)


def _format_json(value: object) -> str:
    rendered = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return rendered if len(rendered) <= 160 else f"{rendered[:157]}..."
