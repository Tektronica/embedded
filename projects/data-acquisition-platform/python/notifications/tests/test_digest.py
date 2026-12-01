import unittest
from datetime import datetime, timedelta, timezone

from data_acquisition.notifications.digest import DigestBuilder
from data_acquisition.shared.records import (
    InstrumentInfo,
    ObservationRecord,
    StreamDefinition,
)
from data_acquisition.shared.units import CELSIUS, FAHRENHEIT

NOW = datetime(2026, 10, 20, 7, 0, tzinfo=timezone.utc)
LOCAL_NOW = datetime(2026, 10, 20, 7, 0, tzinfo=timezone(timedelta(hours=-5)))
TEMPERATURE_KEY = "air-temperature"
HUMIDITY_KEY = "relative-humidity"
TEMPERATURE_STREAM = StreamDefinition(
    instrument_id="sensor-am2302",
    stream_key=TEMPERATURE_KEY,
    value_type="number",
    unit="http://qudt.org/vocab/unit/K",
    metadata={
        "label": "Temperature",
        "quantity_kind_uri": "http://qudt.org/vocab/quantitykind/Temperature",
        "display_unit": "°C",
        "display_scale": 1.0,
        "display_offset": -273.15,
    },
)
HUMIDITY_STREAM = StreamDefinition(
    instrument_id="sensor-am2302",
    stream_key=HUMIDITY_KEY,
    value_type="number",
    unit="http://qudt.org/vocab/unit/UNITLESS",
    metadata={"label": "Relative humidity", "display_unit": "%", "display_scale": 100.0},
)


def celsius(value: float) -> float:
    return value + 273.15


def stored(stream_key: str, value: float, observed_at: datetime) -> ObservationRecord:
    return ObservationRecord(
        instrument_id="sensor-am2302",
        stream_key=stream_key,
        observed_at=observed_at,
        value=value,
    )


def temperature(value_celsius: float, observed_at: datetime) -> ObservationRecord:
    return stored(TEMPERATURE_KEY, celsius(value_celsius), observed_at)


def humidity(fraction: float, observed_at: datetime) -> ObservationRecord:
    return stored(HUMIDITY_KEY, fraction, observed_at)


class ReaderStub:
    def __init__(self, history: dict[str, list[ObservationRecord]]) -> None:
        self._history = history

    def instruments(self) -> list[InstrumentInfo]:
        if not self._history:
            return []
        return [
            InstrumentInfo(
                instrument_id="sensor-am2302",
                node_id="local:rpi-station",
                source="local",
                instrument_type="temperature_humidity",
                instrument_key=None,
                display_name=None,
                location_id="unassigned",
                enabled=True,
                last_contact_at=None,
                last_observed_at=None,
                stream_count=2,
            )
        ]

    def streams(self, instrument_id: str | None = None) -> list[StreamDefinition]:
        if instrument_id not in (None, "sensor-am2302"):
            return []
        return [
            stream.model_copy(update={"instrument_id": instrument_id or "sensor-am2302"})
            for stream in (TEMPERATURE_STREAM, HUMIDITY_STREAM)
        ]

    def observations(
        self,
        instrument_id: str,
        stream_key: str,
        since: datetime | None = None,
        limit: int = 3000,
    ) -> list[ObservationRecord]:
        return [
            item
            for item in self._history.get(stream_key, [])
            if since is None or item.observed_at >= since
        ][:limit]


class DigestBuilderTests(unittest.TestCase):
    def build_body(self, history: dict[str, list[ObservationRecord]], now: datetime = NOW) -> str:
        return DigestBuilder(ReaderStub(history), CELSIUS).build(now).body

    def test_digest_lists_latest_value_with_observed_time_in_display_units(self) -> None:
        history = {
            TEMPERATURE_KEY: [temperature(20, NOW - timedelta(hours=1))],
            HUMIDITY_KEY: [humidity(0.40, NOW - timedelta(hours=1))],
        }
        notification = DigestBuilder(ReaderStub(history), CELSIUS).build(NOW)
        body = notification.body

        self.assertEqual(notification.subject, "Data acquisition platform summary for 2026-10-20")
        self.assertIn("sensor-am2302 (sensor-am2302; location: unassigned)", body)
        self.assertIn("Latest: 20.0 °C (68.0 °F) at 2026-10-20 06:00 UTC", body)
        self.assertIn("Latest: 40.0 % at 2026-10-20 06:00 UTC", body)

    def test_fahrenheit_default_converts_values_and_the_change_since_yesterday(self) -> None:
        history = {
            TEMPERATURE_KEY: [
                temperature(10, NOW - timedelta(hours=25)),
                temperature(20, NOW - timedelta(hours=1)),
            ],
            HUMIDITY_KEY: [
                humidity(0.30, NOW - timedelta(hours=25)),
                humidity(0.40, NOW - timedelta(hours=1)),
            ],
        }

        body = DigestBuilder(ReaderStub(history), FAHRENHEIT).build(NOW).body

        self.assertIn("Latest: 68.0 °F (20.0 °C) at 2026-10-20 06:00 UTC", body)
        self.assertIn("Latest: 40.0 % at 2026-10-20 06:00 UTC", body)
        self.assertIn("Since yesterday: +18.0 °F", body)
        self.assertIn("Since yesterday: +10.0 percentage points", body)

    def test_last_reading_time_is_shown_in_the_local_zone_of_now(self) -> None:
        body = self.build_body(
            {TEMPERATURE_KEY: [temperature(20, LOCAL_NOW - timedelta(hours=1))]},
            LOCAL_NOW,
        )

        self.assertIn("2026-10-20 06:00 UTC-05:00", body)

    def test_last_24_hours_reports_minimum_and_maximum_and_ignores_older_readings(self) -> None:
        body = self.build_body({
            TEMPERATURE_KEY: [
                temperature(0, NOW - timedelta(hours=30)),
                temperature(10, NOW - timedelta(hours=20)),
                temperature(30, NOW - timedelta(hours=10)),
                temperature(20, NOW - timedelta(hours=1)),
            ],
        })

        self.assertIn("24 h (min/max): 10.0 / 30.0 °C (50.0 / 86.0 °F)", body)

    def test_change_since_yesterday_uses_reading_closest_to_24_hours_before_latest(self) -> None:
        latest_at = NOW - timedelta(hours=1)
        body = self.build_body({
            TEMPERATURE_KEY: [
                temperature(10, latest_at - timedelta(hours=24, minutes=20)),
                temperature(12, latest_at - timedelta(hours=24, minutes=5)),
                temperature(14, latest_at - timedelta(hours=23, minutes=40)),
                temperature(20, latest_at),
            ],
        })

        self.assertIn("Since yesterday: +8.0 °C (+14.4 °F)", body)

    def test_change_since_yesterday_can_be_negative(self) -> None:
        latest_at = NOW - timedelta(hours=1)
        body = self.build_body({
            TEMPERATURE_KEY: [
                temperature(25, latest_at - timedelta(hours=24)),
                temperature(20, latest_at),
            ],
        })

        self.assertIn("Since yesterday: -5.0 °C (-9.0 °F)", body)

    def test_change_since_yesterday_is_omitted_when_no_reading_is_within_tolerance(self) -> None:
        latest_at = NOW - timedelta(hours=1)
        body = self.build_body({
            TEMPERATURE_KEY: [
                temperature(10, latest_at - timedelta(hours=24, minutes=31)),
                temperature(14, latest_at - timedelta(hours=23, minutes=29)),
                temperature(20, latest_at),
            ],
        })

        self.assertNotIn("Since yesterday", body)

    def test_change_since_yesterday_accepts_a_reading_exactly_at_the_tolerance(self) -> None:
        latest_at = NOW - timedelta(hours=1)
        body = self.build_body({
            TEMPERATURE_KEY: [
                temperature(10, latest_at - timedelta(hours=24, minutes=30)),
                temperature(20, latest_at),
            ],
        })

        self.assertIn("Since yesterday: +10.0 °C (+18.0 °F)", body)

    def test_daily_table_groups_by_local_day_across_the_midnight_boundary(self) -> None:
        body = self.build_body(
            {
                TEMPERATURE_KEY: [
                    temperature(10, datetime(2026, 10, 19, 4, 30, tzinfo=timezone.utc)),
                    temperature(18, datetime(2026, 10, 19, 15, 0, tzinfo=timezone.utc)),
                    temperature(5, datetime(2026, 10, 20, 4, 30, tzinfo=timezone.utc)),
                    temperature(7, datetime(2026, 10, 20, 5, 30, tzinfo=timezone.utc)),
                    temperature(12, datetime(2026, 10, 20, 11, 0, tzinfo=timezone.utc)),
                ],
            },
            LOCAL_NOW,
        )

        self.assertIn("2026-10-18: 10.0 / 10.0 °C (50.0 / 50.0 °F)", body)
        self.assertIn("2026-10-19: 5.0 / 18.0 °C (41.0 / 64.4 °F)", body)
        self.assertIn("2026-10-20: 7.0 / 12.0 °C (44.6 / 53.6 °F)", body)

    def test_daily_table_is_oldest_first_skips_empty_days_and_covers_seven_local_days(self) -> None:
        def at_noon(day: int) -> datetime:
            return datetime(2026, 10, day, 12, 0, tzinfo=timezone.utc)

        body = self.build_body({
            TEMPERATURE_KEY: [
                temperature(1, at_noon(13)),
                temperature(2, at_noon(14)),
                temperature(3, at_noon(16)),
                temperature(4, NOW - timedelta(hours=1)),
            ],
        })

        rows = [line.split()[0].rstrip(":") for line in body.splitlines() if line.strip().startswith("2026-")]
        self.assertEqual(rows, ["2026-10-14", "2026-10-16", "2026-10-20"])

    def test_series_is_requested_with_a_limit_that_covers_seven_days_of_minute_data(self) -> None:
        requested: list[int] = []

        class RecordingReader(ReaderStub):
            def observations(
                self,
                instrument_id: str,
                stream_key: str,
                since: datetime | None = None,
                limit: int = 3000,
            ) -> list[ObservationRecord]:
                requested.append(limit)
                return super().observations(instrument_id, stream_key, since, limit)

        DigestBuilder(RecordingReader({
            TEMPERATURE_KEY: [temperature(20, NOW - timedelta(hours=1))],
        }), CELSIUS).build(NOW)

        self.assertGreaterEqual(requested[0], 7 * 24 * 60)

    def test_property_with_only_a_stale_latest_reading_falls_back_to_the_latest_value(self) -> None:
        body = self.build_body({
            TEMPERATURE_KEY: [temperature(20, NOW - timedelta(days=10))],
        })

        self.assertIn("24 h (min/max): 20.0 / 20.0 °C (68.0 / 68.0 °F)", body)
        self.assertNotIn("Since yesterday", body)
        self.assertNotIn("Daily (min/max)", body)

    def test_instrument_without_observations_says_so(self) -> None:
        body = self.build_body({TEMPERATURE_KEY: []})

        self.assertIn(
            "sensor-am2302 (sensor-am2302; location: unassigned)\n  No observations yet.",
            body,
        )

    def test_digest_with_no_instruments_says_so(self) -> None:
        notification = DigestBuilder(ReaderStub({}), CELSIUS).build(NOW)

        self.assertIn("No instruments have reported yet.", notification.body)


if __name__ == "__main__":
    unittest.main()
