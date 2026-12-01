import logging
import os
from threading import Thread

from data_acquisition.acquisition.errors import NoInstrumentsDetected
from data_acquisition.acquisition.ingest.http import RemoteIngestHTTPServer, load_pairing_token
from data_acquisition.acquisition.recording import RecordingService
from data_acquisition.acquisition.settings import AcquisitionSettings
from data_acquisition.acquisition.scheduler import AcquisitionScheduler
from data_acquisition.acquisition.sources.local.detection import InstrumentDetector
from data_acquisition.acquisition.sources.local.factory import InstrumentFactory
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter
from data_acquisition.shared.settings import load_env


def main() -> None:
    load_env()
    settings = AcquisitionSettings.from_config()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    detected = InstrumentDetector(InstrumentFactory()).detect(settings.local_instruments)
    recorder = RecordingService(SQLiteRecordWriter(settings.database_path))
    pairing_token = load_pairing_token(os.environ)
    has_enabled_remote_nodes = recorder.has_enabled_remote_nodes()
    if not detected and pairing_token is None and not has_enabled_remote_nodes:
        raise NoInstrumentsDetected(
            "Configure a local instrument, pair a remote node, or set "
            "ACQUISITION_PAIRING_TOKEN"
        )
    scheduler = AcquisitionScheduler(
        detected,
        recorder,
        settings.poll_interval_seconds,
        settings.retention_days,
    )

    ingest_server: RemoteIngestHTTPServer | None = None
    ingest_thread: Thread | None = None
    if pairing_token is not None or has_enabled_remote_nodes:
        ingest_server = RemoteIngestHTTPServer(
            (settings.ingest_host, settings.ingest_port), recorder, pairing_token
        )
        ingest_thread = Thread(
            target=ingest_server.serve_forever,
            name="esp32-http-ingest",
            daemon=True,
        )
        ingest_thread.start()
        logging.info(
            "Listening for ESP32 observations on %s:%d",
            settings.ingest_host,
            settings.ingest_port,
        )

    try:
        scheduler.run()
    finally:
        if ingest_server is not None and ingest_thread is not None:
            ingest_server.shutdown()
            ingest_server.server_close()
            ingest_thread.join()


if __name__ == "__main__":
    main()
