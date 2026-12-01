import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from data_acquisition.acquisition.sources.local.contracts import LocalInstrument
from data_acquisition.acquisition.sources.local.detection import DetectedInstrument
from data_acquisition.acquisition.errors import InvalidAcquisitionConfiguration
from data_acquisition.acquisition.recording import RecordingService


PRUNE_INTERVAL = timedelta(hours=1)


class AcquisitionScheduler:
    """Polls every detected local instrument on one interval; one failure never stops the others."""

    def __init__(
        self,
        detected: list[DetectedInstrument],
        recorder: RecordingService,
        poll_interval_seconds: int,
        retention_days: int,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        if poll_interval_seconds <= 0:
            raise InvalidAcquisitionConfiguration("poll_interval_seconds must be positive")
        if retention_days <= 0:
            raise InvalidAcquisitionConfiguration("retention_days must be positive")
        self._instruments: list[LocalInstrument] = [item.instrument for item in detected]
        self._recorder = recorder
        self._poll_interval_seconds = poll_interval_seconds
        self._retention = timedelta(days=retention_days)
        self._now = now
        self._last_pruned_at: datetime | None = None
        for item in detected:
            recorder.register_instrument(
                item.instrument.instrument_id,
                item.instrument.instrument_type,
                item.location_id,
                item.display_name,
            )
            recorder.record_observations(item.first_reading)

    def collect_once(self) -> int:
        stored = 0
        for instrument in self._instruments:
            try:
                observations = instrument.read()
                stored += self._recorder.record_observations(observations)
            except Exception:
                logging.exception("Reading %s failed", instrument.instrument_id)
        return stored

    def run(self) -> None:
        try:
            self.prune()
            while True:
                time.sleep(self._poll_interval_seconds)
                logging.info("Stored %d observations", self.collect_once())
                if self._prune_is_due():
                    self.prune()
        finally:
            self.close()

    def prune(self) -> None:
        now = self._now()
        self._last_pruned_at = now
        cutoff = now - self._retention
        try:
            pruned = self._recorder.prune_observed_before(cutoff)
        except Exception:
            logging.exception("Pruning observations older than %s failed", cutoff)
            return
        if pruned > 0:
            logging.info("Pruned %d observations older than %s", pruned, cutoff)

    def _prune_is_due(self) -> bool:
        return self._last_pruned_at is None or self._now() - self._last_pruned_at >= PRUNE_INTERVAL

    def close(self) -> None:
        for instrument in self._instruments:
            try:
                instrument.close()
            except Exception:
                logging.exception("Closing %s failed", instrument.instrument_id)
