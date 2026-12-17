"""Unit tests for `ErrorReader` and `ErrorBroadcaster`."""

import unittest

from proto.linuxcnc.status import message_pb2
from python.backend.fake_backend import FakeBackend
from python.backend.interfaces import NotFoundError
from python.reader.error_reader import ErrorBroadcaster, ErrorReader


class ErrorReaderTest(unittest.TestCase):
    def test_empty_queue_raises_not_found(self) -> None:
        backend = FakeBackend()
        reader = ErrorReader(backend.error, backend.constants, clock_ms=lambda: 123456)
        with self.assertRaises(NotFoundError):
            reader.read_error()

    def test_all_known_message_types(self) -> None:
        backend = FakeBackend()
        c = backend.constants
        reader = ErrorReader(backend.error, c, clock_ms=lambda: 1700000000000)

        cases = [
            (c.OPERATOR_ERROR, message_pb2.MESSAGE_TYPE_OPERATOR_ERROR, "joint 0 error"),
            (c.OPERATOR_TEXT, message_pb2.MESSAGE_TYPE_OPERATOR_TEXT, "homing started"),
            (c.OPERATOR_DISPLAY, message_pb2.MESSAGE_TYPE_OPERATOR_DISPLAY, "tool prompt"),
            (c.NML_ERROR, message_pb2.MESSAGE_TYPE_NML_ERROR, "nml failure"),
            (c.NML_TEXT, message_pb2.MESSAGE_TYPE_NML_TEXT, "nml text"),
            (c.NML_DISPLAY, message_pb2.MESSAGE_TYPE_NML_DISPLAY, "nml display"),
        ]
        for kind, _, text in cases:
            backend.error.push(kind, text)

        for _, expected_type, expected_text in cases:
            msg = reader.read_error()
            self.assertEqual(msg.type, expected_type)
            self.assertEqual(msg.message, expected_text)
            self.assertEqual(msg.timestamp_millis, 1700000000000)

        with self.assertRaises(NotFoundError):
            reader.read_error()

    def test_broadcaster_fans_out_to_multiple_subscribers(self) -> None:
        backend = FakeBackend()
        c = backend.constants
        reader = ErrorReader(backend.error, c, clock_ms=lambda: 42)
        broadcaster = ErrorBroadcaster(reader, poll_interval_s=0.01)
        try:
            q1 = broadcaster.subscribe()
            q2 = broadcaster.subscribe()
            backend.error.push(c.OPERATOR_ERROR, "broadcast alert")

            msg1 = q1.get(timeout=2.0)
            msg2 = q2.get(timeout=2.0)
            self.assertIsNotNone(msg1)
            self.assertIsNotNone(msg2)
            assert msg1 is not None and msg2 is not None
            self.assertEqual(msg1.message, "broadcast alert")
            self.assertEqual(msg2.message, "broadcast alert")
            self.assertEqual(msg1.type, message_pb2.MESSAGE_TYPE_OPERATOR_ERROR)
        finally:
            broadcaster.shutdown()


if __name__ == "__main__":
    unittest.main()
