"""Unit tests for the backend interfaces, FakeBackend, and lazy LinuxCncBackend."""

import unittest

from python.backend.fake_backend import FakeBackend
from python.backend.interfaces import (
    BackendUnavailableError,
    CommandTimeoutError,
    FailedPreconditionError,
    NotFoundError,
    StatSnapshot,
)
from python.backend.linuxcnc_backend import LinuxCncBackend


class BackendTest(unittest.TestCase):
    def test_fake_stat_command_and_ini(self) -> None:
        backend = FakeBackend(
            initial_stat=StatSnapshot(joints=3, spindles=1),
            ini_entries={("DISPLAY", "LATHE"): ["1"]},
        )
        snap = backend.stat.poll_snapshot()
        self.assertEqual(snap.joints, 3)
        self.assertEqual(snap.spindles, 1)
        self.assertEqual(backend.stat.poll_count, 1)

        self.assertEqual(backend.ini.findall("DISPLAY", "LATHE"), ["1"])
        self.assertEqual(backend.ini.findall("DISPLAY", "MISSING"), [])

        res = backend.command.state(backend.constants.STATE_ON, timeout=1.0)
        self.assertEqual(res, backend.constants.RCS_DONE)
        snap = backend.stat.poll_snapshot()
        self.assertEqual(snap.task_state, backend.constants.STATE_ON)
        self.assertEqual(snap.estop, 0)
        self.assertTrue(snap.enabled)

    def test_fake_command_timeout(self) -> None:
        backend = FakeBackend()
        backend.command.next_result = -1
        with self.assertRaises(CommandTimeoutError):
            backend.command.abort(timeout=0.5)

    def test_fake_error_channel_fifo(self) -> None:
        backend = FakeBackend()
        self.assertIsNone(backend.error.poll())
        backend.error.push(backend.constants.OPERATOR_ERROR, "limit hit")
        backend.error.push(backend.constants.NML_TEXT, "info")
        self.assertEqual(
            backend.error.poll(), (backend.constants.OPERATOR_ERROR, "limit hit")
        )
        self.assertEqual(
            backend.error.poll(), (backend.constants.NML_TEXT, "info")
        )
        self.assertIsNone(backend.error.poll())

    def test_fake_hal_component_and_system_pins(self) -> None:
        backend = FakeBackend()
        comp = backend.hal.create_component("demo")
        self.assertTrue(backend.hal.component_exists("demo"))
        pin = comp.newpin("speed", backend.constants.HAL_FLOAT, backend.constants.HAL_IO)
        pin.set(12.5)
        self.assertEqual(pin.get(), 12.5)

        comp.ready()
        with self.assertRaises(FailedPreconditionError):
            comp.newpin("late", backend.constants.HAL_BIT, backend.constants.HAL_IN)

        comp.exit()
        self.assertFalse(backend.hal.component_exists("demo"))

        backend.hal.system_pins["motion.in-position"] = True
        self.assertTrue(backend.hal.get_value("motion.in-position"))
        backend.hal.set_p("motion.in-position", "0")
        self.assertFalse(backend.hal.get_value("motion.in-position"))
        with self.assertRaises(NotFoundError):
            backend.hal.get_value("nonexistent.pin")

    def test_linuxcnc_backend_raises_unavailable_when_missing(self) -> None:
        with self.assertRaises(BackendUnavailableError):
            LinuxCncBackend(linuxcnc_python_path="/nonexistent/path/for/test")


if __name__ == "__main__":
    unittest.main()
