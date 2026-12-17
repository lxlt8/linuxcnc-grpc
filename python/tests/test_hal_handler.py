"""Unit tests for `HalHandler` with full lifecycle and typed `HalPinValue`."""

import unittest

from proto.linuxcnc import linuxcnc_pb2
from proto.linuxcnc.hal import pin_pb2
from python.backend.fake_backend import FakeBackend
from python.backend.interfaces import (
    AlreadyExistsError,
    FailedPreconditionError,
    InvalidArgumentError,
    NotFoundError,
)
from python.hal.hal_handler import HalHandler


class HalHandlerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = FakeBackend()
        self.handler = HalHandler(self.backend.hal, self.backend.constants)

    def test_full_component_and_pin_lifecycle(self) -> None:
        comp = self.handler.create_component(
            linuxcnc_pb2.CreateComponentRequest(name="lathe_ui")
        )
        self.assertEqual(comp.name, "lathe_ui")
        self.assertFalse(comp.ready)

        with self.assertRaises(AlreadyExistsError):
            self.handler.create_component(
                linuxcnc_pb2.CreateComponentRequest(name="lathe_ui")
            )

        pin_float = self.handler.create_pin(
            linuxcnc_pb2.CreatePinRequest(
                component_name="lathe_ui",
                name="spindle-rpm",
                type=pin_pb2.HAL_PIN_TYPE_FLOAT,
                dir=pin_pb2.HAL_PIN_DIR_OUT,
                initial_value=pin_pb2.HalPinValue(float_value=1250.5),
            )
        )
        self.assertEqual(pin_float.name, "spindle-rpm")
        self.assertEqual(pin_float.dir, pin_pb2.HAL_PIN_DIR_OUT)
        self.assertAlmostEqual(pin_float.value.float_value, 1250.5)

        pin_bit = self.handler.create_pin(
            linuxcnc_pb2.CreatePinRequest(
                component_name="lathe_ui",
                name="cycle-start",
                type=pin_pb2.HAL_PIN_TYPE_BIT,
                dir=pin_pb2.HAL_PIN_DIR_IN,
                initial_value=pin_pb2.HalPinValue(bit_value=True),
            )
        )
        self.assertTrue(pin_bit.value.bit_value)

        # Mark ready -> blocks further pin creation until unready()
        ready_comp = self.handler.ready_component(
            linuxcnc_pb2.ReadyComponentRequest(name="lathe_ui")
        )
        self.assertTrue(ready_comp.ready)

        with self.assertRaises(FailedPreconditionError):
            self.handler.create_pin(
                linuxcnc_pb2.CreatePinRequest(
                    component_name="lathe_ui",
                    name="too-late",
                    type=pin_pb2.HAL_PIN_TYPE_S32,
                    dir=pin_pb2.HAL_PIN_DIR_IO,
                )
            )

        unready_comp = self.handler.unready_component(
            linuxcnc_pb2.UnreadyComponentRequest(name="lathe_ui")
        )
        self.assertFalse(unready_comp.ready)

        # Read/write managed pin value
        self.handler.set_pin_value(
            linuxcnc_pb2.SetPinValueRequest(
                pin_name="lathe_ui.spindle-rpm",
                value=pin_pb2.HalPinValue(float_value=2400.0),
            )
        )
        got = self.handler.get_pin_value(
            linuxcnc_pb2.GetPinValueRequest(pin_name="lathe_ui.spindle-rpm")
        )
        self.assertAlmostEqual(got.float_value, 2400.0)

        # Read/write arbitrary system HAL pin
        self.backend.hal.system_pins["iocontrol.0.emc-enable-in"] = True
        sys_val = self.handler.get_pin_value(
            linuxcnc_pb2.GetPinValueRequest(pin_name="iocontrol.0.emc-enable-in")
        )
        self.assertTrue(sys_val.bit_value)

        self.handler.set_pin_value(
            linuxcnc_pb2.SetPinValueRequest(
                pin_name="iocontrol.0.emc-enable-in",
                value=pin_pb2.HalPinValue(bit_value=False),
            )
        )
        self.assertFalse(self.backend.hal.system_pins["iocontrol.0.emc-enable-in"])

        # GetPins across single component and all components
        self.assertEqual(
            [
                p.name
                for p in self.handler.get_pins(
                    linuxcnc_pb2.GetPinsRequest(component_name="lathe_ui")
                )
            ],
            ["spindle-rpm", "cycle-start"],
        )
        self.assertEqual(
            len(self.handler.get_pins(linuxcnc_pb2.GetPinsRequest())), 2
        )

        # DeleteComponent exits it
        self.handler.delete_component(
            linuxcnc_pb2.DeleteComponentRequest(name="lathe_ui")
        )
        self.assertEqual(self.handler.get_components(), [])

    def test_validation_and_type_mismatch_errors(self) -> None:
        self.handler.create_component(
            linuxcnc_pb2.CreateComponentRequest(name="panel")
        )
        # Unspecified type or dir rejected
        with self.assertRaises(InvalidArgumentError):
            self.handler.create_pin(
                linuxcnc_pb2.CreatePinRequest(
                    component_name="panel",
                    name="p1",
                    dir=pin_pb2.HAL_PIN_DIR_IN,
                )
            )
        with self.assertRaises(InvalidArgumentError):
            self.handler.create_pin(
                linuxcnc_pb2.CreatePinRequest(
                    component_name="panel",
                    name="p2",
                    type=pin_pb2.HAL_PIN_TYPE_BIT,
                )
            )
        # Mismatched initial_value oneof rejected
        with self.assertRaises(InvalidArgumentError):
            self.handler.create_pin(
                linuxcnc_pb2.CreatePinRequest(
                    component_name="panel",
                    name="p3",
                    type=pin_pb2.HAL_PIN_TYPE_BIT,
                    dir=pin_pb2.HAL_PIN_DIR_IO,
                    initial_value=pin_pb2.HalPinValue(float_value=1.5),
                )
            )
        with self.assertRaises(NotFoundError):
            self.handler.get_pin_value(
                linuxcnc_pb2.GetPinValueRequest(pin_name="missing.pin")
            )


if __name__ == "__main__":
    unittest.main()
