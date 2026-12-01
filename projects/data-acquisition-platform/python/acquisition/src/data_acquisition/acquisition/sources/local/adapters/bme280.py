from datetime import datetime, timezone
import board
import adafruit_bme280.basic as adafruit_bme280
from data_acquisition.shared.records import ObservationRecord
from data_acquisition.acquisition.sources.local.observations import make_observation
from data_acquisition.acquisition.catalog import PRESSURE, RELATIVE_HUMIDITY, TEMPERATURE


class BME280Sensor:
    instrument_type = "pressure"

    def __init__(self, instrument_id: str = "bme280", address: int = 0x76):
        self.instrument_id = instrument_id
        self.i2c = board.I2C()
        self.device = adafruit_bme280.Adafruit_BME280_I2C(self.i2c, address=address)

    def read(self) -> list[ObservationRecord]:
        timestamp = datetime.now(timezone.utc)
        return [
            make_observation(
                self.instrument_id,
                self.instrument_type,
                TEMPERATURE.key,
                float(self.device.temperature) + 273.15,
                TEMPERATURE.si_unit,
                timestamp,
            ),
            make_observation(
                self.instrument_id,
                self.instrument_type,
                RELATIVE_HUMIDITY.key,
                float(self.device.relative_humidity) / 100,
                RELATIVE_HUMIDITY.si_unit,
                timestamp,
            ),
            make_observation(
                self.instrument_id,
                self.instrument_type,
                PRESSURE.key,
                float(self.device.pressure) * 100,
                PRESSURE.si_unit,
                timestamp,
            ),
        ]

    def close(self) -> None:
        pass
