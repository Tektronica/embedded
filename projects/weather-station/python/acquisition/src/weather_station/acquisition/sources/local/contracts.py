from typing import Protocol

from weather_station.shared.measurements import Measurement


class LocalSensor(Protocol):
    sensor_id: str
    sensor_type: str

    def read(self) -> list[Measurement]: ...
    def close(self) -> None: ...
