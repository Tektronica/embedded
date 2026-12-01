import sqlite3
from pathlib import Path

from data_acquisition.shared.errors import (
    ConfigurationPersistenceError,
    DatabaseUnavailable,
)


class SQLiteConfigurationWriter:
    """Writes only operator-editable node and instrument metadata."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)

    def set_node_metadata(
        self, node_id: str, display_name: str | None, location_id: str
    ) -> bool:
        return self._update(
            "UPDATE nodes SET display_name = ?, location_id = ? WHERE node_id = ?",
            (display_name, location_id, node_id),
        )

    def set_instrument_metadata(
        self, instrument_id: str, display_name: str | None, location_id: str
    ) -> bool:
        return self._update(
            "UPDATE instruments SET display_name = ?, location_id = ? WHERE instrument_id = ?",
            (display_name, location_id, instrument_id),
        )

    def _update(self, query: str, values: tuple[str | None, str, str]) -> bool:
        if not self.database_path.exists():
            raise DatabaseUnavailable(
                f"No database at {self.database_path}. Start the acquisition service to create it."
            )
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self.database_path, timeout=10)
            connection.execute("PRAGMA busy_timeout = 10000")
            cursor = connection.execute(query, values)
            connection.commit()
            return cursor.rowcount == 1
        except sqlite3.Error as error:
            if connection is not None:
                connection.rollback()
            raise ConfigurationPersistenceError(
                "SQLite configuration update failed"
            ) from error
        finally:
            if connection is not None:
                connection.close()
