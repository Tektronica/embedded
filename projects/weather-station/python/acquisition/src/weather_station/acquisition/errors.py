from weather_station.shared.errors import WeatherStationError


class InvalidSensorId(WeatherStationError):
    code = "invalid_sensor_id"


class InvalidDeviceId(WeatherStationError):
    code = "invalid_device_id"


class InvalidSensorKey(WeatherStationError):
    code = "invalid_sensor_key"


class InvalidLocationId(WeatherStationError):
    code = "invalid_location_id"


class InvalidSensorConfiguration(WeatherStationError):
    code = "invalid_sensor_configuration"


class SensorUnavailable(WeatherStationError):
    code = "sensor_unavailable"


class SensorReadError(WeatherStationError):
    code = "sensor_read_error"


class SensorNotRegistered(WeatherStationError):
    code = "sensor_not_registered"


class InvalidAcquisitionConfiguration(WeatherStationError):
    code = "invalid_acquisition_configuration"


class InvalidIngestionConfiguration(WeatherStationError):
    code = "invalid_ingestion_configuration"


class NoSensorsDetected(WeatherStationError):
    code = "no_sensors_detected"
