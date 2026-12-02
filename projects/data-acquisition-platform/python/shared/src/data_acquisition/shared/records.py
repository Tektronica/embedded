from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator
from pydantic_core import PydanticCustomError

LOCAL_NODE_ID = "local:rpi-station"


class StreamSpecification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    stream_key: str = Field(min_length=1)
    value_type: Literal["number", "string", "boolean", "json"]
    unit: str = ""
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class StreamDefinition(StreamSpecification):
    instrument_id: str = Field(min_length=1)


class NodeInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    node_id: str
    source: Literal["local", "remote"]
    enabled: bool
    display_name: str | None
    location_id: str
    last_contact_at: datetime | None
    instrument_count: int


class InstrumentInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    instrument_id: str
    node_id: str
    source: Literal["local", "remote"]
    instrument_type: str
    instrument_key: str | None
    display_name: str | None
    location_id: str
    enabled: bool
    last_contact_at: datetime | None
    last_observed_at: datetime | None
    stream_count: int


class ObservationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID = Field(default_factory=uuid4)
    instrument_id: str = Field(min_length=1)
    stream_key: str = Field(min_length=1)
    observed_at: datetime
    received_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    value: JsonValue
    quality: str = "valid"
    uncertainty: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @field_validator("observed_at", "received_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise PydanticCustomError("timezone_required", "timestamps must include a timezone")
        return value


class ObservationAggregate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    observed_at: datetime
    value: float
    count: int


class EventRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID = Field(default_factory=uuid4)
    event_type: str = Field(min_length=1)
    occurred_at: datetime
    received_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    payload: JsonValue = Field(default_factory=dict)
    node_id: str | None = None
    instrument_id: str | None = None
    schema_version: int = Field(default=1, ge=1)

    @field_validator("occurred_at", "received_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise PydanticCustomError("timezone_required", "timestamps must include a timezone")
        return value


class ArtifactRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    artifact_id: UUID = Field(default_factory=uuid4)
    media_type: str = Field(min_length=1)
    uri: str = Field(min_length=1)
    observed_at: datetime
    received_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    node_id: str | None = None
    instrument_id: str | None = None
    stream_key: str | None = None
    checksum_sha256: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")
    size_bytes: int | None = Field(default=None, ge=0)
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("observed_at", "received_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise PydanticCustomError("timezone_required", "timestamps must include a timezone")
        return value
