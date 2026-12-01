import math
from dataclasses import dataclass
from typing import Any

from data_acquisition.notifications.errors import InvalidAlarmConfiguration

ALARM_KEYS = frozenset({"instrument_id", "stream_key", "above", "below", "hysteresis"})


@dataclass(frozen=True)
class AlarmRule:
    instrument_id: str
    stream_key: str
    above: float | None
    below: float | None
    hysteresis: float

    @property
    def key(self) -> str:
        return f"{self.instrument_id}/{self.stream_key}"


def read_alarm_rules(document: dict[str, Any]) -> list[AlarmRule]:
    entries = document.get("alarms", [])
    if not isinstance(entries, list):
        raise InvalidAlarmConfiguration("Config section 'alarms' must be an array")
    rules = [_read_rule(index, entry) for index, entry in enumerate(entries)]
    seen: set[str] = set()
    for rule in rules:
        if rule.key in seen:
            raise InvalidAlarmConfiguration(f"Config section 'alarms' has a duplicate rule for {rule.key}")
        seen.add(rule.key)
    return rules


def _read_rule(index: int, entry: Any) -> AlarmRule:
    name = f"alarms[{index}]"
    if not isinstance(entry, dict):
        raise InvalidAlarmConfiguration(f"Config key '{name}' must be an object")
    unknown = set(entry) - ALARM_KEYS
    if unknown:
        raise InvalidAlarmConfiguration(f"Config key '{name}' has unknown keys: {', '.join(sorted(unknown))}")
    instrument_id = _read_text(entry, name, "instrument_id")
    stream_key = _read_text(entry, name, "stream_key")
    above = _read_optional_number(entry, name, "above")
    below = _read_optional_number(entry, name, "below")
    if above is None and below is None:
        raise InvalidAlarmConfiguration(f"Config key '{name}' needs 'above' or 'below'")
    hysteresis = _read_optional_number(entry, name, "hysteresis") or 0.0
    if hysteresis < 0:
        raise InvalidAlarmConfiguration(f"Config key '{name}.hysteresis' must not be negative")
    if above is not None and below is not None and above - below <= 2 * hysteresis:
        raise InvalidAlarmConfiguration(
            f"Config key '{name}' needs 'above' minus 'below' to exceed twice 'hysteresis'"
        )
    return AlarmRule(instrument_id, stream_key, above, below, hysteresis)


def _read_text(entry: dict[str, Any], name: str, key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or value != value.strip():
        raise InvalidAlarmConfiguration(
            f"Config key '{name}.{key}' must be 1 to 128 characters with no surrounding whitespace"
        )
    return value


def _read_optional_number(entry: dict[str, Any], name: str, key: str) -> float | None:
    if key not in entry:
        return None
    value = entry[key]
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise InvalidAlarmConfiguration(f"Config key '{name}.{key}' must be a number")
    return float(value)
