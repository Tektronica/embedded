from dataclasses import dataclass
from pathlib import Path

from data_acquisition.acquisition.config import (
    LocalSensorConfig,
    parse_sensor_configs,
)
from data_acquisition.acquisition.errors import (
    InvalidAcquisitionConfiguration,
    InvalidIngestionConfiguration,
)
from data_acquisition.shared.settings import (
    DEFAULT_CONFIG_PATH,
    database_path,
    load_config,
    read_int,
    read_positive_int,
    read_section,
)

SENSORS_KEYS = frozenset({"interval_seconds", "retention_days", "devices"})
INGESTION_KEYS = frozenset({"host", "port"})


@dataclass(frozen=True)
class AcquisitionSettings:
    database_path: Path
    interval_seconds: int
    retention_days: int
    sensors: list[LocalSensorConfig]
    ingest_host: str
    ingest_port: int

    @classmethod
    def from_config(cls, config_path: Path = DEFAULT_CONFIG_PATH) -> "AcquisitionSettings":
        document = load_config(config_path)
        section = read_section(document, "sensors", SENSORS_KEYS, InvalidAcquisitionConfiguration)
        ingestion = read_section(
            document, "ingestion", INGESTION_KEYS, InvalidIngestionConfiguration
        )
        host = ingestion.get("host", "0.0.0.0")
        if not isinstance(host, str) or not host or host != host.strip():
            raise InvalidIngestionConfiguration(
                "Config key 'ingestion.host' must be a non-empty host name or IP address"
            )
        port = read_int(
            ingestion, "ingestion", "port", 8765, InvalidIngestionConfiguration
        )
        if not 1 <= port <= 65535:
            raise InvalidIngestionConfiguration("Config key 'ingestion.port' must be from 1 to 65535")
        return cls(
            database_path=database_path(config_path),
            interval_seconds=read_positive_int(
                section, "sensors", "interval_seconds", 60, InvalidAcquisitionConfiguration
            ),
            retention_days=read_positive_int(
                section, "sensors", "retention_days", 30, InvalidAcquisitionConfiguration
            ),
            sensors=parse_sensor_configs(section.get("devices", [])),
            ingest_host=host,
            ingest_port=port,
        )
