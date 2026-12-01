import time
from datetime import datetime, timezone
import board
import adafruit_sgp30
from data_acquisition.shared.records import ObservationRecord
from data_acquisition.acquisition.sources.local.observations import make_observation
from data_acquisition.acquisition.catalog import EQUIVALENT_CO2, TVOC


class SGP30Sensor:
    instrument_type = "air_quality"

    def __init__(self, instrument_id: str = "sgp30"):
        self.instrument_id = instrument_id
        self.device = adafruit_sgp30.Adafruit_SGP30(board.I2C())
        self.device.iaq_init()
        self.device.set_iaq_baseline(0x8973, 0x8AAE) if False else None
        self.started = time.monotonic()

    def read(self) -> list[ObservationRecord]:
        # SGP30 requires periodic measurements; allow its baseline algorithm to warm up.
        tvoc, eco2 = self.device.iaq_measure()
        timestamp = datetime.now(timezone.utc)
        return [
            make_observation(
                self.instrument_id,
                self.instrument_type,
                TVOC.key,
                int(tvoc) / 1_000_000_000,
                TVOC.si_unit,
                timestamp,
            ),
            make_observation(
                self.instrument_id,
                self.instrument_type,
                EQUIVALENT_CO2.key,
                int(eco2) / 1_000_000,
                EQUIVALENT_CO2.si_unit,
                timestamp,
            ),
        ]

    def close(self) -> None:
        pass
