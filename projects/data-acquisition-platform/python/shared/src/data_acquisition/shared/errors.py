class PlatformError(Exception):
    code = "data_acquisition_error"


class UnknownInstrumentType(PlatformError):
    code = "unknown_instrument_type"


class UnknownStream(PlatformError):
    code = "unknown_stream"


class InvalidStreamUnit(PlatformError):
    code = "invalid_stream_unit"


class RecordPersistenceError(PlatformError):
    code = "record_persistence_error"


class ConfigurationPersistenceError(PlatformError):
    code = "configuration_persistence_error"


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


class InstrumentRegistrationConflict(PlatformError):
    code = "instrument_registration_conflict"


class NodeRegistrationConflict(PlatformError):
    code = "node_registration_conflict"


class ConfigFileError(PlatformError):
    code = "config_file_error"


class InvalidStorageConfiguration(PlatformError):
    code = "invalid_storage_configuration"


class InvalidStatusConfiguration(PlatformError):
    code = "invalid_status_configuration"


class InvalidRetentionConfiguration(PlatformError):
    code = "invalid_retention_configuration"


class InvalidDisplayConfiguration(PlatformError):
    code = "invalid_display_configuration"
