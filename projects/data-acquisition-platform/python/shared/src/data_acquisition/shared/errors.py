class PlatformError(Exception):
    code = "data_acquisition_error"


class UnknownSensorType(PlatformError):
    code = "unknown_sensor_type"


class UnknownProperty(PlatformError):
    code = "unknown_property"


class InvalidMeasurementUnit(PlatformError):
    code = "invalid_measurement_unit"


class MeasurementPersistenceError(PlatformError):
    code = "measurement_persistence_error"


class ConfigurationPersistenceError(PlatformError):
    code = "configuration_persistence_error"


class MeasurementIdentityConflict(PlatformError):
    code = "measurement_identity_conflict"


class RecordIdentityConflict(PlatformError):
    code = "record_identity_conflict"


class StreamDefinitionConflict(PlatformError):
    code = "stream_definition_conflict"


class StreamNotRegistered(PlatformError):
    code = "stream_not_registered"


class DatabaseUnavailable(PlatformError):
    code = "database_unavailable"


class SchemaVersionMismatch(PlatformError):
    code = "schema_version_mismatch"


class SensorRegistrationConflict(PlatformError):
    code = "sensor_registration_conflict"


class DeviceRegistrationConflict(PlatformError):
    code = "device_registration_conflict"


class ConfigFileError(PlatformError):
    code = "config_file_error"


class InvalidStorageConfiguration(PlatformError):
    code = "invalid_storage_configuration"


class InvalidStatusConfiguration(PlatformError):
    code = "invalid_status_configuration"


class InvalidDisplayConfiguration(PlatformError):
    code = "invalid_display_configuration"
