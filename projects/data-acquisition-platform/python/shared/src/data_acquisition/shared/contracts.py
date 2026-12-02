from datetime import datetime
from typing import Protocol

from data_acquisition.shared.records import (
    ArtifactRecord,
    EventRecord,
    InstrumentInfo,
    NodeInfo,
    ObservationAggregate,
    ObservationRecord,
    StreamDefinition,
    StreamSpecification,
)


class RecordReader(Protocol):
    def nodes(self) -> list[NodeInfo]: ...
    def instruments(self) -> list[InstrumentInfo]: ...
    def streams(self, instrument_id: str | None = None) -> list[StreamDefinition]: ...
    def recent_observations(
        self, since: datetime | None = None, limit: int = 100
    ) -> list[ObservationRecord]: ...
    def latest_observation_before(self, cutoff: datetime) -> ObservationRecord | None: ...
    def observations(
        self, instrument_id: str, stream_key: str, since: datetime | None = None, limit: int = 3000
    ) -> list[ObservationRecord]: ...
    def aggregate_observations(
        self,
        instrument_id: str,
        stream_key: str,
        since: datetime,
        until: datetime,
        bucket_seconds: int,
        limit: int = 1000,
    ) -> list[ObservationAggregate]: ...
    def events(
        self, since: datetime | None = None, event_type: str | None = None, limit: int = 3000
    ) -> list[EventRecord]: ...
    def artifacts(
        self, instrument_id: str | None = None, since: datetime | None = None, limit: int = 3000
    ) -> list[ArtifactRecord]: ...


class RecordWriter(Protocol):
    def register_node(
        self, node_id: str, source: str, credential_hash: str | None = None
    ) -> None: ...
    def register_instrument(
        self,
        instrument_id: str,
        node_id: str,
        instrument_type: str,
        instrument_key: str | None = None,
        display_name: str | None = None,
        location_id: str | None = None,
    ) -> None: ...
    def register_stream(self, stream: StreamDefinition) -> None: ...
    def save_observation(self, observation: ObservationRecord) -> bool: ...
    def save_observations(
        self, observations: list[ObservationRecord], node_id: str | None = None
    ) -> int: ...
    def save_event(self, event: EventRecord) -> bool: ...
    def save_artifact(self, artifact: ArtifactRecord) -> bool: ...
    def delete_observed_before(self, cutoff: datetime) -> int: ...


class NodeRegistryWriter(Protocol):
    def instrument_type(self, instrument_id: str, node_id: str | None = None) -> str | None: ...
    def list_instruments(self) -> list[tuple[str, str | None, str, str, str, str]]: ...
    def enroll_remote_node(
        self,
        node_id: str,
        instruments: list[tuple[str, str, list[StreamSpecification]]],
        credential_hash: str,
    ) -> list[tuple[str, str]]: ...
    def authenticate_node(self, credential_hash: str) -> str | None: ...
    def has_enabled_remote_nodes(self) -> bool: ...
    def list_remote_nodes(self) -> list[tuple[str, bool, str | None]]: ...
    def disable_remote_node(self, node_id: str) -> bool: ...
    def set_instrument_location(self, instrument_id: str, location_id: str) -> bool: ...
    def set_instrument_name(self, instrument_id: str, display_name: str) -> bool: ...


class ConfigurationWriter(Protocol):
    def set_node_metadata(
        self, node_id: str, display_name: str | None, location_id: str
    ) -> bool: ...
    def set_instrument_metadata(
        self, instrument_id: str, display_name: str | None, location_id: str
    ) -> bool: ...


class AcquisitionWriter(RecordWriter, NodeRegistryWriter, Protocol):
    pass
