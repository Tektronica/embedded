from datetime import datetime
from hashlib import sha256

from data_acquisition.acquisition.errors import (
    InvalidDeviceId,
    InvalidLocationId,
    InvalidSensorConfiguration,
    InvalidSensorId,
    InvalidSensorKey,
    SensorNotRegistered,
)
from data_acquisition.shared.contracts import MeasurementWriter
from data_acquisition.shared.errors import UnknownSensorType
from data_acquisition.shared.measurements import Measurement
from data_acquisition.shared.registry import get_sensor_definition, validate_measurement


class RecordingService:
    """Registers sensors and validates readings against the catalog before they reach the writer."""

    def __init__(self, writer: MeasurementWriter) -> None:
        self._writer = writer

    def register_sensor(
        self,
        sensor_id: str,
        sensor_type: str,
        location_id: str | None = None,
        display_name: str | None = None,
    ) -> None:
        self._validate_identifier(sensor_id, InvalidSensorId, "sensor_id")
        get_sensor_definition(sensor_type)
        if location_id is not None:
            self._validate_identifier(location_id, InvalidLocationId, "location_id")
        if display_name is not None:
            self._validate_identifier(display_name, InvalidSensorConfiguration, "name")
        self._writer.register_sensor(sensor_id, sensor_type, location_id, display_name)

    def enroll_remote_device(
        self, device_id: str, sensors: list[tuple[str, str]], credential: str
    ) -> list[tuple[str, str]]:
        self._validate_identifier(device_id, InvalidDeviceId, "device_id")
        if device_id.startswith("local:"):
            raise InvalidDeviceId("device_id must not use the reserved 'local:' prefix")
        if not sensors:
            raise InvalidSensorConfiguration("at least one sensor is required for pairing")
        sensor_keys: set[str] = set()
        for sensor_key, sensor_type in sensors:
            self._validate_identifier(sensor_key, InvalidSensorKey, "sensor_key")
            if sensor_key in sensor_keys:
                raise InvalidSensorKey(f"sensor_key {sensor_key!r} is repeated")
            sensor_keys.add(sensor_key)
            get_sensor_definition(sensor_type)
        credential_hash = sha256(credential.encode("utf-8")).hexdigest()
        return self._writer.enroll_remote_device(device_id, sensors, credential_hash)

    def authenticate_remote_device(self, credential: str) -> str | None:
        credential_hash = sha256(credential.encode("utf-8")).hexdigest()
        return self._writer.authenticate_remote_device(credential_hash)

    def has_remote_devices(self) -> bool:
        return self._writer.has_remote_devices()

    def list_remote_devices(self) -> list[tuple[str, bool, str | None]]:
        return self._writer.list_remote_devices()

    def list_sensors(self) -> list[tuple[str, str | None, str, str, str, str]]:
        return self._writer.list_sensors()

    def revoke_remote_device(self, device_id: str) -> bool:
        return self._writer.revoke_remote_device(device_id)

    def set_sensor_location(self, sensor_id: str, location_id: str) -> bool:
        self._validate_identifier(sensor_id, InvalidSensorId, "sensor_id")
        self._validate_identifier(location_id, InvalidLocationId, "location_id")
        return self._writer.set_sensor_location(sensor_id, location_id)

    def set_sensor_name(self, sensor_id: str, display_name: str) -> bool:
        self._validate_identifier(sensor_id, InvalidSensorId, "sensor_id")
        self._validate_identifier(display_name, InvalidSensorConfiguration, "name")
        return self._writer.set_sensor_name(sensor_id, display_name)

    def sensor_type_for_device(self, device_id: str, sensor_id: str) -> str:
        return self._sensor_type(sensor_id, device_id)

    def record_many(self, measurements: list[Measurement]) -> int:
        return self._record_many(measurements, None)

    def record_many_for_device(
        self, device_id: str, measurements: list[Measurement]
    ) -> int:
        return self._record_many(measurements, device_id)

    def _record_many(self, measurements: list[Measurement], device_id: str | None) -> int:
        validated = [
            validate_measurement(self._sensor_type(item.sensor_id, device_id), item)
            for item in measurements
        ]
        return self._writer.save_many(validated)

    def prune_observed_before(self, cutoff: datetime) -> int:
        return self._writer.delete_observed_before(cutoff)

    def _sensor_type(self, sensor_id: str, device_id: str | None) -> str:
        sensor_type = self._writer.sensor_type(sensor_id, device_id)
        if sensor_type is None:
            if device_id is None:
                raise SensorNotRegistered(f"Sensor {sensor_id!r} is not registered")
            raise SensorNotRegistered(
                f"Sensor {sensor_id!r} is not registered to device {device_id!r}"
            )
        try:
            get_sensor_definition(sensor_type)
        except UnknownSensorType as error:
            raise SensorNotRegistered(f"Sensor {sensor_id!r} has an unknown type") from error
        return sensor_type

    @staticmethod
    def _validate_identifier(value: str, error_type: type[Exception], name: str) -> None:
        if not value or len(value) > 128 or value != value.strip():
            raise error_type(f"{name} must be 1 to 128 characters with no surrounding whitespace")
