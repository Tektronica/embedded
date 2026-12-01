from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from data_acquisition.shared.measurements import Measurement, StoredMeasurement
from data_acquisition.shared.records import (
    ArtifactRecord,
    DeviceInfo,
    EventRecord,
    NodeInfo,
    ObservationRecord,
    StreamDefinition,
)


@dataclass(frozen=True)
class RegisteredSensor:
    sensor_id: str
    sensor_type: str
    source: str
    device_id: str
    location_id: str
    device_enabled: bool
    node_last_contact_at: datetime | None
    display_name: str | None = None

    @property
    def device_last_seen_at(self) -> datetime | None:
        return self.node_last_contact_at

    @property
    def node_id(self) -> str:
        return self.device_id


class RecordReader(Protocol):
    def nodes(self) -> list[NodeInfo]: ...
    def devices(self) -> list[DeviceInfo]: ...
    def streams(self, device_id: str | None = None) -> list[StreamDefinition]: ...
    def recent_observations(
        self, since: datetime | None = None, limit: int = 100
    ) -> list[ObservationRecord]: ...
    def observations(
        self, device_id: str, stream_key: str, since: datetime | None = None, limit: int = 3000
    ) -> list[ObservationRecord]: ...
    def events(
        self, since: datetime | None = None, event_type: str | None = None, limit: int = 3000
    ) -> list[EventRecord]: ...
    def artifacts(
        self, device_id: str | None = None, since: datetime | None = None, limit: int = 3000
    ) -> list[ArtifactRecord]: ...


class MeasurementReader(RecordReader, Protocol):
    def registered_sensors(self) -> list[RegisteredSensor]: ...
    def sensor_type(self, sensor_id: str) -> str | None: ...
    def latest(self) -> list[StoredMeasurement]: ...
    def latest_before(self, cutoff: datetime) -> list[StoredMeasurement]: ...
    def latest_for_sensor(self, sensor_id: str) -> list[StoredMeasurement]: ...
    def series(
        self,
        sensor_id: str,
        property_id: str,
        since: datetime,
        limit: int = 3000,
    ) -> list[StoredMeasurement]: ...


class RecordWriter(Protocol):
    def register_node(
        self, node_id: str, source: str, credential_hash: str | None = None
    ) -> None: ...
    def register_device(
        self,
        device_id: str,
        node_id: str,
        device_type: str,
        device_key: str | None = None,
        display_name: str | None = None,
        location_id: str | None = None,
    ) -> None: ...
    def register_stream(self, stream: StreamDefinition) -> None: ...
    def save_observation(self, observation: ObservationRecord) -> bool: ...
    def save_event(self, event: EventRecord) -> bool: ...
    def save_artifact(self, artifact: ArtifactRecord) -> bool: ...


class ConfigurationWriter(Protocol):
    def set_node_metadata(
        self, node_id: str, display_name: str | None, location_id: str
    ) -> bool: ...
    def set_device_metadata(
        self, device_id: str, display_name: str | None, location_id: str
    ) -> bool: ...


class MeasurementWriter(RecordWriter, Protocol):
    def register_sensor(
        self,
        sensor_id: str,
        sensor_type: str,
        location_id: str | None = None,
        display_name: str | None = None,
    ) -> None: ...
    def enroll_remote_device(
        self, device_id: str, sensors: list[tuple[str, str]], credential_hash: str
    ) -> list[tuple[str, str]]: ...
    def authenticate_remote_device(self, credential_hash: str) -> str | None: ...
    def has_remote_devices(self) -> bool: ...
    def list_remote_devices(self) -> list[tuple[str, bool, str | None]]: ...
    def list_sensors(
        self,
    ) -> list[tuple[str, str | None, str, str, str, str]]: ...
    def revoke_remote_device(self, device_id: str) -> bool: ...
    def set_sensor_location(self, sensor_id: str, location_id: str) -> bool: ...
    def set_sensor_name(self, sensor_id: str, display_name: str) -> bool: ...
    def sensor_type(self, sensor_id: str, device_id: str | None = None) -> str | None: ...
    def save(self, measurement: Measurement) -> UUID: ...
    def save_many(self, measurements: list[Measurement]) -> int: ...
    def delete_observed_before(self, cutoff: datetime) -> int: ...
