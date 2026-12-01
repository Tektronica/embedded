import json
import unittest
from pathlib import Path
from typing import Any

from data_acquisition.notifications.alarm_rules import AlarmRule, read_alarm_rules
from data_acquisition.notifications.errors import InvalidAlarmConfiguration

RULE = {
    "instrument_id": "instrument-am2302",
    "stream_key": "air-temperature",
    "above": 35.0,
    "below": 0.0,
    "hysteresis": 1.0,
}


def read(*rules: Any) -> list[AlarmRule]:
    return read_alarm_rules({"alarms": list(rules)})


class AlarmRulesTests(unittest.TestCase):
    def test_reads_a_full_rule(self) -> None:
        self.assertEqual(
            read(RULE),
            [AlarmRule("instrument-am2302", "air-temperature", 35.0, 0.0, 1.0)],
        )

    def test_example_config_alarm_is_valid(self) -> None:
        example = Path(__file__).resolve().parents[2] / "config.example.json"
        document = json.loads(example.read_text(encoding="utf-8"))

        self.assertEqual(
            read_alarm_rules(document),
            [AlarmRule("ambient-outdoor-01", "air-temperature", 35.0, 0.0, 1.0)],
        )

    def test_missing_section_means_no_rules(self) -> None:
        self.assertEqual(read_alarm_rules({}), [])

    def test_one_threshold_and_default_hysteresis(self) -> None:
        rule = read(
            {"instrument_id": "a", "stream_key": "air-pressure", "below": 990}
        )[0]
        self.assertEqual((rule.above, rule.below, rule.hysteresis), (None, 990.0, 0.0))

    def test_section_and_each_rule_must_have_the_expected_shape(self) -> None:
        with self.assertRaisesRegex(InvalidAlarmConfiguration, "must be an array"):
            read_alarm_rules({"alarms": {}})
        with self.assertRaisesRegex(InvalidAlarmConfiguration, "must be an object"):
            read("x")

    def test_missing_both_thresholds_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidAlarmConfiguration, "'above' or 'below'"):
            read({"instrument_id": "a", "stream_key": "air-temperature"})

    def test_bool_wrong_type_and_non_finite_numbers_are_rejected(self) -> None:
        for key in ("above", "below", "hysteresis"):
            for value in (True, "5", None, float("nan"), float("inf")):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(InvalidAlarmConfiguration, "must be a number"):
                        read({**RULE, key: value})

    def test_negative_hysteresis_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidAlarmConfiguration, "negative"):
            read({**RULE, "hysteresis": -1})

    def test_unknown_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidAlarmConfiguration, "unknown keys: abov"):
            read({**RULE, "abov": 3})

    def test_instrument_and_stream_keys_must_be_nonempty_strings(self) -> None:
        for key in ("instrument_id", "stream_key"):
            for value in ("", " instrument", 5):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(InvalidAlarmConfiguration, key):
                        read({**RULE, key: value})

    def test_duplicate_instrument_and_stream_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidAlarmConfiguration, "duplicate"):
            read(RULE, {**RULE, "above": 40})

    def test_same_stream_on_another_instrument_is_allowed(self) -> None:
        self.assertEqual(
            len(read(RULE, {**RULE, "instrument_id": "instrument-bme280"})), 2
        )

    def test_band_must_exceed_twice_the_hysteresis(self) -> None:
        with self.assertRaisesRegex(InvalidAlarmConfiguration, "twice"):
            read({**RULE, "above": 2.0, "below": 0.0, "hysteresis": 1.0})
        self.assertEqual(
            len(read({**RULE, "above": 2.5, "below": 0.0, "hysteresis": 1.0}),), 1
        )


if __name__ == "__main__":
    unittest.main()
