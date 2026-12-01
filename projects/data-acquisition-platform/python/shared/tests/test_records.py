import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from data_acquisition.shared.db.sqlite_reader import SQLiteRecordReader
from data_acquisition.shared.db.sqlite_writer import SQLiteRecordWriter
from data_acquisition.shared.errors import RecordIdentityConflict, StreamDefinitionConflict
from data_acquisition.shared.records import (
    ArtifactRecord,
    EventRecord,
    ObservationRecord,
    StreamDefinition,
)


class TypedRecordPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "platform.sqlite3"
        self.writer = SQLiteRecordWriter(self.path)
        self.reader = SQLiteRecordReader(self.path)
        self.writer.register_node("camera-node-01", "remote", "credential-hash")
        self.writer.register_instrument(
            "camera-01", "camera-node-01", "camera", display_name="Test camera"
        )
        self.writer.register_stream(
            StreamDefinition(
                instrument_id="camera-01",
                stream_key="capture-metadata",
                value_type="json",
                metadata={"purpose": "capture metadata"},
            )
        )

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_persists_json_observations_by_stream(self) -> None:
        observation = ObservationRecord(
            instrument_id="camera-01",
            stream_key="capture-metadata",
            observed_at=datetime(2026, 12, 1, 12, tzinfo=timezone.utc),
            value={"width": 640, "height": 480},
        )

        self.assertTrue(self.writer.save_observation(observation))
        self.assertFalse(self.writer.save_observation(observation))
        self.assertEqual(
            self.reader.streams("camera-01"),
            [
                StreamDefinition(
                    instrument_id="camera-01",
                    stream_key="capture-metadata",
                    value_type="json",
                    metadata={"purpose": "capture metadata"},
                )
            ],
        )
        self.assertEqual(
            self.reader.observations("camera-01", "capture-metadata"),
            [observation],
        )

    def test_rejects_observation_that_does_not_match_stream_type(self) -> None:
        self.writer.register_stream(
            StreamDefinition(
                instrument_id="camera-01",
                stream_key="frame-count",
                value_type="number",
            )
        )
        observation = ObservationRecord(
            instrument_id="camera-01",
            stream_key="frame-count",
            observed_at=datetime.now(timezone.utc),
            value="many",
        )

        with self.assertRaises(StreamDefinitionConflict):
            self.writer.save_observation(observation)

    def test_persists_events_and_artifact_references_idempotently(self) -> None:
        now = datetime.now(timezone.utc)
        event = EventRecord(
            event_type="capture.completed",
            occurred_at=now,
            instrument_id="camera-01",
            payload={"frames": 3},
        )
        artifact = ArtifactRecord(
            media_type="image/jpeg",
            uri="file:///var/lib/platform/captures/frame.jpg",
            observed_at=now,
            instrument_id="camera-01",
            stream_key="capture-metadata",
            metadata={"camera": "front-door"},
        )

        self.assertTrue(self.writer.save_event(event))
        self.assertFalse(self.writer.save_event(event))
        self.assertTrue(self.writer.save_artifact(artifact))
        self.assertFalse(self.writer.save_artifact(artifact))
        self.assertEqual(
            self.reader.events(),
            [event.model_copy(update={"node_id": "camera-node-01"})],
        )
        self.assertEqual(
            self.reader.artifacts(),
            [artifact.model_copy(update={"node_id": "camera-node-01"})],
        )

        with self.assertRaises(RecordIdentityConflict):
            self.writer.save_event(event.model_copy(update={"payload": {"frames": 4}}))


if __name__ == "__main__":
    unittest.main()
