from datetime import datetime
from hashlib import sha256

from data_acquisition.acquisition.errors import (
    InvalidNodeId,
    InvalidLocationId,
    InvalidInstrumentConfiguration,
    InvalidInstrumentId,
    InvalidInstrumentKey,
    InstrumentNotRegistered,
)
from data_acquisition.shared.contracts import AcquisitionWriter
from data_acquisition.shared.errors import UnknownInstrumentType
from data_acquisition.shared.records import (
    LOCAL_NODE_ID,
    ObservationRecord,
    StreamDefinition,
    StreamSpecification,
)
from data_acquisition.acquisition.catalog import (
    StreamProfile,
    get_instrument_profile,
)


class RecordingService:
    """Registers instruments and validates observations before they reach persistence."""

    def __init__(self, writer: AcquisitionWriter) -> None:
        self._writer = writer

    def register_instrument(
        self,
        instrument_id: str,
        instrument_type: str,
        location_id: str | None = None,
        display_name: str | None = None,
    ) -> None:
        self._validate_identifier(instrument_id, InvalidInstrumentId, "instrument_id")
        profile = get_instrument_profile(instrument_type)
        if location_id is not None:
            self._validate_identifier(location_id, InvalidLocationId, "location_id")
        if display_name is not None:
            self._validate_identifier(display_name, InvalidInstrumentConfiguration, "name")
        self._writer.register_node(LOCAL_NODE_ID, "local")
        self._writer.register_instrument(
            instrument_id,
            LOCAL_NODE_ID,
            instrument_type,
            display_name=display_name,
            location_id=location_id,
        )
        for prop in profile.streams:
            self._writer.register_stream(
                StreamDefinition(
                    instrument_id=instrument_id,
                    **self._stream_specification(prop).model_dump(),
                )
            )

    def enroll_remote_node(
        self, node_id: str, instruments: list[tuple[str, str]], credential: str
    ) -> list[tuple[str, str]]:
        self._validate_identifier(node_id, InvalidNodeId, "node_id")
        if node_id.startswith("local:"):
            raise InvalidNodeId("node_id must not use the reserved 'local:' prefix")
        if not instruments:
            raise InvalidInstrumentConfiguration("at least one instrument is required for pairing")
        instrument_keys: set[str] = set()
        enrollment: list[tuple[str, str, list[StreamSpecification]]] = []
        for instrument_key, instrument_type in instruments:
            self._validate_identifier(instrument_key, InvalidInstrumentKey, "instrument_key")
            if instrument_key in instrument_keys:
                raise InvalidInstrumentKey(f"instrument_key {instrument_key!r} is repeated")
            instrument_keys.add(instrument_key)
            profile = get_instrument_profile(instrument_type)
            enrollment.append(
                (
                    instrument_key,
                    instrument_type,
                    [self._stream_specification(prop) for prop in profile.streams],
                )
            )
        credential_hash = sha256(credential.encode("utf-8")).hexdigest()
        return self._writer.enroll_remote_node(node_id, enrollment, credential_hash)

    def authenticate_node(self, credential: str) -> str | None:
        credential_hash = sha256(credential.encode("utf-8")).hexdigest()
        return self._writer.authenticate_node(credential_hash)

    def has_enabled_remote_nodes(self) -> bool:
        return self._writer.has_enabled_remote_nodes()

    def list_remote_nodes(self) -> list[tuple[str, bool, str | None]]:
        return self._writer.list_remote_nodes()

    def list_instruments(self) -> list[tuple[str, str | None, str, str, str, str]]:
        return self._writer.list_instruments()

    def disable_remote_node(self, node_id: str) -> bool:
        return self._writer.disable_remote_node(node_id)

    def set_instrument_location(self, instrument_id: str, location_id: str) -> bool:
        self._validate_identifier(instrument_id, InvalidInstrumentId, "instrument_id")
        self._validate_identifier(location_id, InvalidLocationId, "location_id")
        return self._writer.set_instrument_location(instrument_id, location_id)

    def set_instrument_name(self, instrument_id: str, display_name: str) -> bool:
        self._validate_identifier(instrument_id, InvalidInstrumentId, "instrument_id")
        self._validate_identifier(display_name, InvalidInstrumentConfiguration, "name")
        return self._writer.set_instrument_name(instrument_id, display_name)

    def instrument_type_for_node(self, node_id: str, instrument_id: str) -> str:
        return self._instrument_type(instrument_id, node_id)

    def record_observations(self, observations: list[ObservationRecord]) -> int:
        return self._record_observations(observations, None)

    def record_observations_for_node(
        self, node_id: str, observations: list[ObservationRecord]
    ) -> int:
        return self._record_observations(observations, node_id)

    def _record_observations(
        self, observations: list[ObservationRecord], node_id: str | None
    ) -> int:
        for item in observations:
            instrument_type = self._instrument_type(item.instrument_id, node_id)
            profile = get_instrument_profile(instrument_type)
            if not any(prop.key == item.stream_key for prop in profile.streams):
                raise InstrumentNotRegistered(
                    f"Stream {item.stream_key!r} is not registered for instrument "
                    f"{item.instrument_id!r}"
                )
        return self._writer.save_observations(observations, node_id=node_id)

    def prune_observed_before(self, cutoff: datetime) -> int:
        return self._writer.delete_observed_before(cutoff)

    def _instrument_type(self, instrument_id: str, node_id: str | None) -> str:
        instrument_type = self._writer.instrument_type(instrument_id, node_id)
        if instrument_type is None:
            if node_id is None:
                raise InstrumentNotRegistered(f"Instrument {instrument_id!r} is not registered")
            raise InstrumentNotRegistered(
                f"Instrument {instrument_id!r} is not registered to node {node_id!r}"
            )
        try:
            get_instrument_profile(instrument_type)
        except UnknownInstrumentType as error:
            raise InstrumentNotRegistered(
                f"Instrument {instrument_id!r} has an unknown type"
            ) from error
        return instrument_type

    @staticmethod
    def _stream_specification(prop: StreamProfile) -> StreamSpecification:
        return StreamSpecification(
            stream_key=prop.key,
            value_type="number",
            unit=prop.si_unit,
            metadata={
                "label": prop.label,
                "quantity_kind_uri": prop.quantity_kind_uri,
                "display_unit": prop.display_unit,
                "display_scale": prop.display_scale,
                "display_offset": prop.display_offset,
            },
        )

    @staticmethod
    def _validate_identifier(value: str, error_type: type[Exception], name: str) -> None:
        if not value or len(value) > 128 or value != value.strip():
            raise error_type(f"{name} must be 1 to 128 characters with no surrounding whitespace")
