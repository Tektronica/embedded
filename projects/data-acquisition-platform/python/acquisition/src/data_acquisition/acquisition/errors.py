from data_acquisition.shared.errors import PlatformError


class InvalidSensorId(PlatformError):
    code = "invalid_sensor_id"


class InvalidDeviceId(PlatformError):
    code = "invalid_device_id"


class InvalidSensorKey(PlatformError):
    code = "invalid_sensor_key"


class InvalidLocationId(PlatformError):
    code = "invalid_location_id"


class InvalidSensorConfiguration(PlatformError):
    code = "invalid_sensor_configuration"


class SensorUnavailable(PlatformError):
    code = "sensor_unavailable"


class SensorReadError(PlatformError):
    code = "sensor_read_error"


class SensorNotRegistered(PlatformError):
    code = "sensor_not_registered"


class InvalidAcquisitionConfiguration(PlatformError):
    code = "invalid_acquisition_configuration"


class InvalidIngestionConfiguration(PlatformError):
    code = "invalid_ingestion_configuration"


class NoSensorsDetected(PlatformError):
    code = "no_sensors_detected"
