import unittest
from datetime import datetime, timedelta, timezone

from data_acquisition.notifications.alarm_rules import AlarmRule
from data_acquisition.notifications.alarm_state import AlarmState
from data_acquisition.notifications.alarms import (
    AlarmReading,
    FreshnessEvent,
    FreshnessEventKind,
    InstrumentSnapshot,
    ThresholdEvent,
    ThresholdEventKind,
    evaluate_alarms,
    format_notification,
)
from data_acquisition.shared.records import StreamDefinition
from data_acquisition.shared.units import TEMPERATURE_QUANTITY_KIND
from data_acquisition.shared.units import CELSIUS, FAHRENHEIT

ZONE = timezone(timedelta(hours=-5), "EST")
NOW = datetime(2026, 10, 21, 14, 5, tzinfo=ZONE)
STALE_AFTER = timedelta(minutes=5)
RULE = AlarmRule("sensor-am2302", "air-temperature", above=35.0, below=0.0, hysteresis=1.0)
ABOVE_ONLY = AlarmRule("sensor-am2302", "air-temperature", above=35.0, below=None, hysteresis=1.0)
BELOW_ONLY = AlarmRule("sensor-am2302", "air-temperature", above=None, below=0.0, hysteresis=1.0)


TEMPERATURE = StreamDefinition(
    instrument_id="sensor-am2302",
    stream_key="air-temperature",
    value_type="number",
    unit="http://qudt.org/vocab/unit/K",
    metadata={
        "label": "Temperature",
        "quantity_kind_uri": TEMPERATURE_QUANTITY_KIND,
        "display_unit": "°C",
        "display_scale": 1.0,
        "display_offset": -273.15,
    },
)


def celsius_reading(value: float, observed_at: datetime) -> AlarmReading:
    return AlarmReading(TEMPERATURE, value, observed_at)


def snapshot(value: float, age: timedelta = timedelta(0)) -> dict[str, InstrumentSnapshot]:
    observed_at = NOW - age
    reading = celsius_reading(value, observed_at)
    return {"sensor-am2302": InstrumentSnapshot(observed_at, {"air-temperature": reading})}


def state(*sides: str, stale: bool = False) -> AlarmState:
    thresholds = {RULE.key: frozenset(sides)} if sides else {}
    return AlarmState(thresholds, frozenset({"sensor-am2302"}) if stale else frozenset())


def kinds(events: list[ThresholdEvent | FreshnessEvent]) -> list[str]:
    return [event.kind.value for event in events]


class ThresholdTests(unittest.TestCase):
    def evaluate(self, rule: AlarmRule, value: float, previous: AlarmState) -> tuple[AlarmState, list[str]]:
        new_state, events = evaluate_alarms([rule], snapshot(value), previous, NOW, STALE_AFTER)
        return new_state, kinds(events)

    def test_above_triggers_when_value_passes_the_limit(self) -> None:
        new_state, events = self.evaluate(ABOVE_ONLY, 35.1, state())

        self.assertEqual(events, ["above"])
        self.assertEqual(new_state, state("above"))

    def test_value_equal_to_the_limit_does_not_trigger(self) -> None:
        self.assertEqual(self.evaluate(ABOVE_ONLY, 35.0, state()), (state(), []))

    def test_above_holds_inside_the_band(self) -> None:
        self.assertEqual(self.evaluate(ABOVE_ONLY, 34.5, state("above")), (state("above"), []))
        self.assertEqual(self.evaluate(ABOVE_ONLY, 34.0, state("above")), (state("above"), []))

    def test_above_clears_below_the_band(self) -> None:
        self.assertEqual(self.evaluate(ABOVE_ONLY, 33.9, state("above")), (state(), ["back below"]))

    def test_below_triggers_holds_and_clears(self) -> None:
        self.assertEqual(self.evaluate(BELOW_ONLY, -0.1, state()), (state("below"), ["below"]))
        self.assertEqual(self.evaluate(BELOW_ONLY, 0.5, state("below")), (state("below"), []))
        self.assertEqual(self.evaluate(BELOW_ONLY, 1.0, state("below")), (state("below"), []))
        self.assertEqual(self.evaluate(BELOW_ONLY, 1.1, state("below")), (state(), ["back above"]))

    def test_inside_the_band_with_no_prior_state_stays_quiet(self) -> None:
        self.assertEqual(self.evaluate(RULE, 20.0, state()), (state(), []))

    def test_sequence_around_the_threshold_alerts_once_per_crossing(self) -> None:
        current = state()
        sent: list[str] = []
        for value in (34.9, 35.1, 34.9, 35.2, 34.5, 33.9, 34.9, 35.1):
            current, events = self.evaluate(ABOVE_ONLY, value, current)
            sent.extend(events)

        self.assertEqual(sent, ["above", "back below", "above"])

    def test_first_run_past_a_threshold_triggers(self) -> None:
        self.assertEqual(self.evaluate(RULE, 40.0, AlarmState.empty()), (state("above"), ["above"]))
        self.assertEqual(self.evaluate(RULE, -5.0, AlarmState.empty()), (state("below"), ["below"]))

    def test_event_carries_the_limit_and_reading(self) -> None:
        _, events = evaluate_alarms([RULE], snapshot(33.0), state("above"), NOW, STALE_AFTER)

        event = events[0]
        assert isinstance(event, ThresholdEvent)
        self.assertEqual(event.kind, ThresholdEventKind.BACK_BELOW)
        self.assertEqual(event.limit, 34.0)
        self.assertEqual(event.reading.value, 33.0)


class StaleTests(unittest.TestCase):
    def test_old_reading_triggers_stale(self) -> None:
        old = snapshot(20.0, age=timedelta(minutes=6))

        new_state, events = evaluate_alarms([RULE], old, state(), NOW, STALE_AFTER)

        self.assertEqual(kinds(events), ["stale"])
        self.assertEqual(new_state, state(stale=True))

    def test_reading_exactly_at_the_limit_is_fresh(self) -> None:
        _, events = evaluate_alarms([RULE], snapshot(20.0, age=STALE_AFTER), state(), NOW, STALE_AFTER)

        self.assertEqual(events, [])

    def test_stale_alerts_once_while_it_lasts(self) -> None:
        old = snapshot(20.0, age=timedelta(minutes=30))

        new_state, events = evaluate_alarms([RULE], old, state(stale=True), NOW, STALE_AFTER)

        self.assertEqual((new_state, events), (state(stale=True), []))

    def test_fresh_reading_clears_stale_without_notification(self) -> None:
        new_state, events = evaluate_alarms([RULE], snapshot(20.0), state(stale=True), NOW, STALE_AFTER)

        self.assertEqual(events, [])
        self.assertEqual(new_state, state())

    def test_thresholds_hold_while_stale(self) -> None:
        old = snapshot(10.0, age=timedelta(minutes=30))

        new_state, events = evaluate_alarms([RULE], old, state("above", stale=True), NOW, STALE_AFTER)

        self.assertEqual((new_state, events), (state("above", stale=True), []))

    def test_thresholds_are_evaluated_again_when_fresh_data_resumes(self) -> None:
        _, events = evaluate_alarms([RULE], snapshot(10.0), state("above", stale=True), NOW, STALE_AFTER)

        self.assertEqual(kinds(events), ["back below"])

    def test_each_sensor_gets_its_own_stale_transition(self) -> None:
        other_rule = AlarmRule("sensor-bme280", "air-temperature", 30.0, None, 0.0)

        new_state, events = evaluate_alarms(
            [RULE, other_rule],
            {},
            state(stale=True),
            NOW,
            STALE_AFTER,
        )

        self.assertEqual(kinds(events), ["stale"])
        self.assertEqual(new_state.stale, frozenset({"sensor-am2302", "sensor-bme280"}))

    def test_unknown_sensor_is_stale_with_no_readings(self) -> None:
        new_state, events = evaluate_alarms([RULE], {}, state(), NOW, STALE_AFTER)

        self.assertEqual(new_state, state(stale=True))
        event = events[0]
        assert isinstance(event, FreshnessEvent)
        self.assertEqual((event.kind, event.last_observed_at), (FreshnessEventKind.STALE, None))

    def test_missing_property_on_a_fresh_sensor_holds_state(self) -> None:
        rule = AlarmRule("sensor-am2302", "air-pressure", above=1000.0, below=None, hysteresis=0.0)
        previous = AlarmState({rule.key: frozenset({"above"})}, frozenset())

        new_state, events = evaluate_alarms([rule], snapshot(20.0), previous, NOW, STALE_AFTER)

        self.assertEqual((new_state, events), (previous, []))

    def test_sensor_with_two_rules_reports_stale_once(self) -> None:
        other = AlarmRule("sensor-am2302", "relative-humidity", above=90.0, below=None, hysteresis=0.0)

        _, events = evaluate_alarms([RULE, other], {}, AlarmState.empty(), NOW, STALE_AFTER)

        self.assertEqual(kinds(events), ["stale"])


class StateCleanupTests(unittest.TestCase):
    def test_entries_for_removed_rules_are_dropped(self) -> None:
        previous = AlarmState(
            {RULE.key: frozenset({"above"}), "gone/air-pressure": frozenset({"below"})},
            frozenset({"gone"}),
        )

        new_state, events = evaluate_alarms([RULE], snapshot(36.0), previous, NOW, STALE_AFTER)

        self.assertEqual(new_state, state("above"))
        self.assertEqual(events, [])


class FormatTests(unittest.TestCase):
    def test_one_event_uses_the_plain_subject(self) -> None:
        _, events = evaluate_alarms([RULE], snapshot(36.2), state(), NOW, STALE_AFTER)

        notification = format_notification(events, NOW, CELSIUS)

        self.assertEqual(notification.subject, "Data acquisition platform alarm")
        self.assertEqual(
            notification.body,
            "sensor-am2302 temperature above 35.0 °C (95.0 °F): "
            "now 36.2 °C (97.2 °F) (2026-10-21 14:05 EST)\n",
        )

    def test_fahrenheit_prints_limit_and_value_converted_from_si(self) -> None:
        _, events = evaluate_alarms([RULE], snapshot(36.2), state(), NOW, STALE_AFTER)

        notification = format_notification(events, NOW, FAHRENHEIT)

        self.assertEqual(
            notification.body,
            "sensor-am2302 temperature above 95.0 °F (35.0 °C): "
            "now 97.2 °F (36.2 °C) (2026-10-21 14:05 EST)\n",
        )

    def test_every_event_kind_has_a_line(self) -> None:
        reading = celsius_reading(33.8, NOW)
        seen = NOW - timedelta(minutes=25)
        events = [
            ThresholdEvent(ThresholdEventKind.BACK_BELOW, "sensor-am2302", 34.0, reading),
            ThresholdEvent(ThresholdEventKind.BELOW, "sensor-am2302", 0.0, celsius_reading(-1.5, NOW)),
            ThresholdEvent(ThresholdEventKind.BACK_ABOVE, "sensor-am2302", 1.0, celsius_reading(1.5, NOW)),
            FreshnessEvent(FreshnessEventKind.STALE, "sensor-am2302", seen),
            FreshnessEvent(FreshnessEventKind.STALE, "sensor-bme280", None),
        ]

        notification = format_notification(events, NOW, CELSIUS)

        self.assertEqual(notification.subject, "Data acquisition platform alarm: 5 events")
        self.assertEqual(
            notification.body.splitlines(),
            [
                "sensor-am2302 temperature back below 34.0 °C (93.2 °F): "
                "now 33.8 °C (92.8 °F) (2026-10-21 14:05 EST)",
                "sensor-am2302 temperature below 0.0 °C (32.0 °F): "
                "now -1.5 °C (29.3 °F) (2026-10-21 14:05 EST)",
                "sensor-am2302 temperature back above 1.0 °C (33.8 °F): "
                "now 1.5 °C (34.7 °F) (2026-10-21 14:05 EST)",
                "sensor-am2302 stale: no observation since 2026-10-21 13:40 EST",
                "sensor-bme280 stale: no observations yet",
            ],
        )

    def test_times_convert_to_the_local_zone(self) -> None:
        reading = celsius_reading(36.0, datetime(2026, 10, 21, 19, 3, tzinfo=timezone.utc))
        event = ThresholdEvent(ThresholdEventKind.ABOVE, "sensor-am2302", 35.0, reading)

        self.assertIn("(2026-10-21 14:03 EST)", format_notification([event], NOW, CELSIUS).body)


if __name__ == "__main__":
    unittest.main()
