import logging
from datetime import datetime

from data_acquisition.notifications.digest import DigestBuilder
from data_acquisition.notifications.email import EmailNotifier
from data_acquisition.notifications.settings import NotificationSettings
from data_acquisition.shared.db.sqlite_reader import SQLiteMeasurementReader


def main() -> None:
    """Sends one digest and exits. A systemd timer runs it on a schedule."""
    settings = NotificationSettings.from_config()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    digest = DigestBuilder(SQLiteMeasurementReader(settings.database_path), settings.unit_system)
    EmailNotifier(settings.smtp).send(digest.build(datetime.now().astimezone()))
    logging.info("Sent data acquisition platform digest")


if __name__ == "__main__":
    main()
