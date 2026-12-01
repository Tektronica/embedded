from datetime import datetime, timezone
from data_acquisition.shared.records import ObservationRecord
from data_acquisition.acquisition.sources.local.observations import make_observation
from data_acquisition.acquisition.catalog import LIGHTNING_COUNT, LIGHTNING_DISTANCE


class AS3935Sensor:
    """Basic event counter. Configure an IRQ pin and event handling for lightning details."""

    instrument_type = "lightning"

    def __init__(self, instrument_id: str = "lightning", address: int = 0x03):
        import adafruit_as3935
        import board

        self.instrument_id = instrument_id
        self.device = adafruit_as3935.AS3935(board.I2C(), address=address)
        self.interrupt_count = 0
        self.last_distance_km = None
        self.last_event = None

    def read(self) -> list[ObservationRecord]:
        timestamp = datetime.now(timezone.utc)
        observations = [
            make_observation(
                self.instrument_id,
                self.instrument_type,
                LIGHTNING_COUNT.key,
                float(self.interrupt_count),
                LIGHTNING_COUNT.si_unit,
                timestamp,
            )
        ]
        if self.last_distance_km is not None:
            observations.append(
                make_observation(
                    self.instrument_id,
                    self.instrument_type,
                    LIGHTNING_DISTANCE.key,
                    float(self.last_distance_km) * 1000,
                    LIGHTNING_DISTANCE.si_unit,
                    timestamp,
                )
            )
        return observations

    def close(self) -> None:
        pass
