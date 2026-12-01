from datetime import datetime, timezone
from w1thermsensor import W1ThermSensor
from data_acquisition.acquisition.errors import InstrumentUnavailable
from data_acquisition.shared.records import ObservationRecord
from data_acquisition.acquisition.sources.local.observations import make_observation
from data_acquisition.acquisition.catalog import TEMPERATURE


class DS18B20Sensor:
    instrument_type = "probe_temperature"

    def __init__(self, instrument_id: str = "probe-temperature", sensor_index: int = 0):
        self.instrument_id = instrument_id
        sensors = W1ThermSensor.get_available_sensors()
        if not sensors or sensor_index >= len(sensors):
            raise InstrumentUnavailable("No DS18B20 detected; enable 1-Wire and check wiring")
        self.device = sensors[sensor_index]

    def read(self) -> list[ObservationRecord]:
        return [
            make_observation(
                self.instrument_id,
                self.instrument_type,
                TEMPERATURE.key,
                float(self.device.get_temperature()) + 273.15,
                TEMPERATURE.si_unit,
                datetime.now(timezone.utc),
            )
        ]

    def close(self) -> None:
        pass
