from data_acquisition.shared.errors import PlatformError


class InvalidInstrumentId(PlatformError):
    code = "invalid_instrument_id"


class InvalidNodeId(PlatformError):
    code = "invalid_node_id"


class InvalidInstrumentKey(PlatformError):
    code = "invalid_instrument_key"


class InvalidLocationId(PlatformError):
    code = "invalid_location_id"


class InvalidInstrumentConfiguration(PlatformError):
    code = "invalid_instrument_configuration"


class InstrumentUnavailable(PlatformError):
    code = "instrument_unavailable"


class InstrumentReadError(PlatformError):
    code = "instrument_read_error"


class InstrumentNotRegistered(PlatformError):
    code = "instrument_not_registered"


class InvalidAcquisitionConfiguration(PlatformError):
    code = "invalid_acquisition_configuration"


class InvalidIngestionConfiguration(PlatformError):
    code = "invalid_ingestion_configuration"


class NoInstrumentsDetected(PlatformError):
    code = "no_instruments_detected"
