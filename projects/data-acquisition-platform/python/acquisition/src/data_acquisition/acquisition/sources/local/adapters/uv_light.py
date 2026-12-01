from datetime import datetime, timezone
import board
import adafruit_veml6075
import adafruit_bh1750
from data_acquisition.shared.records import ObservationRecord
from data_acquisition.acquisition.sources.local.observations import make_observation
from data_acquisition.acquisition.catalog import ILLUMINANCE, UV_INDEX


class VEML6075Sensor:
    instrument_type = "uv"

    def __init__(self, instrument_id: str = "uv"):
        self.instrument_id = instrument_id
        self.device = adafruit_veml6075.VEML6075(board.I2C())

    def read(self) -> list[ObservationRecord]:
        return [
            make_observation(
                self.instrument_id,
                self.instrument_type,
                UV_INDEX.key,
                float(self.device.uv_index),
                UV_INDEX.si_unit,
                datetime.now(timezone.utc),
            )
        ]

    def close(self) -> None:
        pass


class BH1750Sensor:
    instrument_type = "light"

    def __init__(self, instrument_id: str = "ambient-light"):
        self.instrument_id = instrument_id
        self.device = adafruit_bh1750.BH1750(board.I2C())

    def read(self) -> list[ObservationRecord]:
        return [
            make_observation(
                self.instrument_id,
                self.instrument_type,
                ILLUMINANCE.key,
                float(self.device.lux),
                ILLUMINANCE.si_unit,
                datetime.now(timezone.utc),
            )
        ]

    def close(self) -> None:
        pass
