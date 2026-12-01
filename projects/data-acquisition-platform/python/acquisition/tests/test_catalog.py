import unittest

from data_acquisition.acquisition.catalog import (
    INSTRUMENT_PROFILES,
    get_instrument_profile,
    get_stream_profile,
)
from data_acquisition.shared.errors import UnknownInstrumentType, UnknownStream


class InstrumentCatalogTests(unittest.TestCase):
    def test_primary_stream_is_in_each_instrument_profile(self) -> None:
        for profile in INSTRUMENT_PROFILES.values():
            with self.subTest(instrument_type=profile.key):
                self.assertIn(profile.primary_stream, profile.streams)

    def test_looks_up_instrument_and_stream_profiles(self) -> None:
        profile = get_instrument_profile("temperature_humidity")
        stream = get_stream_profile("temperature_humidity", "air-temperature")

        self.assertIn(stream, profile.streams)
        self.assertEqual(stream.si_unit, "http://qudt.org/vocab/unit/K")

    def test_unknown_instrument_type_and_stream_are_rejected(self) -> None:
        with self.assertRaises(UnknownInstrumentType):
            get_instrument_profile("unknown")
        with self.assertRaises(UnknownStream):
            get_stream_profile("temperature_humidity", "unknown")


if __name__ == "__main__":
    unittest.main()
