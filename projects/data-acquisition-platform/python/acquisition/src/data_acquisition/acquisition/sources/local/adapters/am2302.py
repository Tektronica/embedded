import time
from datetime import datetime
from datetime import timezone

from data_acquisition.acquisition.errors import InstrumentReadError
from data_acquisition.shared.records import ObservationRecord
from data_acquisition.acquisition.sources.local.observations import make_observation
from data_acquisition.acquisition.catalog import RELATIVE_HUMIDITY, TEMPERATURE


class AM2302Sensor:
    instrument_type = "temperature_humidity"

    def __init__(self, instrument_id: str = "am2302", gpio_pin: int = 4):
        import adafruit_dht
        import board

        self.instrument_id = instrument_id
        self.device = adafruit_dht.DHT22(
            getattr(board, f"D{gpio_pin}"), use_pulseio=False
        )

    def read(self) -> list[ObservationRecord]:
        last_error = None
        for attempt in range(3):
            try:
                timestamp = datetime.now(timezone.utc)
                temperature_c = float(self.device.temperature)
                humidity_percent = float(self.device.humidity)
                return [
                    make_observation(
                        self.instrument_id,
                        self.instrument_type,
                        TEMPERATURE.key,
                        temperature_c + 273.15,
                        TEMPERATURE.si_unit,
                        timestamp,
                    ),
                    make_observation(
                        self.instrument_id,
                        self.instrument_type,
                        RELATIVE_HUMIDITY.key,
                        humidity_percent / 100,
                        RELATIVE_HUMIDITY.si_unit,
                        timestamp,
                    ),
                ]
            except RuntimeError as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(2)
        raise InstrumentReadError("AM2302 read failed after 3 attempts") from last_error

    def close(self) -> None:
        self.device.exit()
