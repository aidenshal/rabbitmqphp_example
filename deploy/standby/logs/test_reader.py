"""Offline examples with a fake channel and an invented event."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reader


class ReaderChecks(unittest.TestCase):
    def test_check_is_passive_only(self):
        channel = Mock()
        channel.queue_declare.return_value.method = SimpleNamespace(message_count=7, consumer_count=1)
        output = io.StringIO()
        with redirect_stdout(output):
            reader.serve(channel, "--check")
        channel.queue_declare.assert_called_once_with(queue="applyweek.errors", passive=True)
        self.assertEqual(len(channel.method_calls), 1)
        self.assertIn("Ready 7 consumers 1", output.getvalue())

    def test_explicit_consumer(self):
        channel = Mock()
        channel.queue_declare.return_value.method = SimpleNamespace(message_count=0, consumer_count=0)
        with redirect_stdout(io.StringIO()):
            reader.serve(channel, "--consume")
        channel.basic_qos.assert_called_once_with(prefetch_count=1)
        channel.basic_consume.assert_called_once_with(
            queue="applyweek.errors", on_message_callback=reader.record, auto_ack=False)
        channel.start_consuming.assert_called_once_with()

    def test_record_before_acknowledgement(self):
        event = dict(environment="prod", event="registration_duplicate",
                     event_id="1" * 32, timestamp="2026-12-01T00:00:00+00:00",
                     source_host="it490server2", extra="omit me")
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "evidence.jsonl"
            def ack(delivery_tag):
                self.assertEqual(delivery_tag, 71)
                line = json.loads(target.read_text())
                self.assertEqual(line["event_id"], event["event_id"])
                self.assertEqual(line["event"], event["event"])
                self.assertNotIn("extra", line)
            channel = Mock()
            channel.basic_ack.side_effect = ack
            with patch.object(reader, "JOURNAL", target):
                reader.record(channel, SimpleNamespace(delivery_tag=71), None, json.dumps(event).encode())
            channel.basic_ack.assert_called_once()


if __name__ == "__main__":
    unittest.main()
