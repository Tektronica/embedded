import subprocess
from dataclasses import dataclass
from typing import Protocol

SYSTEMD_UNITS = (
    "weather-acquisition.service",
    "weather-web.service",
    "weather-alarm.timer",
    "weather-digest.timer",
)


@dataclass(frozen=True)
class UnitStatus:
    name: str
    state: str


class SystemdStatusProvider(Protocol):
    def statuses(self) -> tuple[UnitStatus, ...]: ...


class SystemdStatusReader:
    def statuses(self) -> tuple[UnitStatus, ...]:
        return tuple(_unit_status(unit) for unit in SYSTEMD_UNITS)


def _unit_status(unit: str) -> UnitStatus:
    try:
        result = subprocess.run(
            ["systemctl", "is-active", unit],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except FileNotFoundError:
        return UnitStatus(unit, "systemd unavailable")
    except subprocess.TimeoutExpired:
        return UnitStatus(unit, "status check timed out")
    state = result.stdout.strip()
    return UnitStatus(unit, state or "unknown")
