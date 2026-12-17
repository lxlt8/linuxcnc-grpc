"""Unit tests for `CommandWriter` against the cleaned-up proto schema."""

import unittest

from proto.linuxcnc import linuxcnc_pb2
from proto.linuxcnc.status import common_pb2, motion_pb2, task_pb2
from python.backend.fake_backend import FakeBackend
from python.backend.interfaces import CommandTimeoutError, InvalidArgumentError
from python.writer.command_writer import CommandWriter


class CommandWriterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = FakeBackend()
        self.c = self.backend.constants
        self.writer = CommandWriter(
            self.backend.command, self.c, command_timeout=3.0
        )

    def test_unspecified_enums_rejected_for_safety(self) -> None:
        with self.assertRaises(InvalidArgumentError):
            self.writer.set_task_mode(linuxcnc_pb2.SetTaskModeRequest())
        with self.assertRaises(InvalidArgumentError):
            self.writer.set_task_state(linuxcnc_pb2.SetTaskStateRequest())
        with self.assertRaises(InvalidArgumentError):
            self.writer.set_auto(linuxcnc_pb2.SetAutoRequest())
        with self.assertRaises(InvalidArgumentError):
            self.writer.set_motion_mode(linuxcnc_pb2.SetMotionModeRequest())
        with self.assertRaises(InvalidArgumentError):
            self.writer.jog_continuous(linuxcnc_pb2.JogContinuousRequest())
        with self.assertRaises(InvalidArgumentError):
            self.writer.jog_incremental(linuxcnc_pb2.JogIncrementalRequest())
        with self.assertRaises(InvalidArgumentError):
            self.writer.jog_stop(linuxcnc_pb2.JogStopRequest())
        with self.assertRaises(InvalidArgumentError):
            self.writer.set_spindle(linuxcnc_pb2.SetSpindleRequest())

    def test_task_mode_and_state_explicit_mappings(self) -> None:
        for proto_mode, expected_lc in (
            (task_pb2.TASK_MODE_MANUAL, self.c.MODE_MANUAL),
            (task_pb2.TASK_MODE_AUTO, self.c.MODE_AUTO),
            (task_pb2.TASK_MODE_MDI, self.c.MODE_MDI),
        ):
            res = self.writer.set_task_mode(
                linuxcnc_pb2.SetTaskModeRequest(task_mode=proto_mode)
            )
            self.assertEqual(res, common_pb2.COMMAND_RESULT_DONE)
            self.assertEqual(self.backend.command.history[-1].args, (expected_lc,))

        for proto_state, expected_lc in (
            (task_pb2.TASK_STATE_ESTOP, self.c.STATE_ESTOP),
            (task_pb2.TASK_STATE_ESTOP_RESET, self.c.STATE_ESTOP_RESET),
            (task_pb2.TASK_STATE_OFF, self.c.STATE_OFF),
            (task_pb2.TASK_STATE_ON, self.c.STATE_ON),
        ):
            res = self.writer.set_task_state(
                linuxcnc_pb2.SetTaskStateRequest(task_state=proto_state)
            )
            self.assertEqual(res, common_pb2.COMMAND_RESULT_DONE)
            self.assertEqual(self.backend.command.history[-1].args, (expected_lc,))

    def test_all_commands_including_new_python_api_coverage(self) -> None:
        DONE = common_pb2.COMMAND_RESULT_DONE

        self.assertEqual(self.writer.task_abort(), DONE)
        self.assertEqual(self.writer.reset_interpreter(), DONE)
        self.assertEqual(
            self.writer.load_task_plan(
                linuxcnc_pb2.LoadTaskPlanRequest(file_name="/nc/test.ngc")
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.send_mdi_command(
                linuxcnc_pb2.SendMdiCommandRequest(command="G0 X0")
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_auto(
                linuxcnc_pb2.SetAutoRequest(
                    auto_mode=task_pb2.AUTO_MODE_RUN, from_line=5
                )
            ),
            DONE,
        )
        self.assertEqual(
            self.backend.command.history[-1].args, (self.c.AUTO_RUN, 5)
        )
        self.assertEqual(
            self.writer.set_block_delete(
                linuxcnc_pb2.SetBlockDeleteRequest(enabled=True)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_optional_stop(
                linuxcnc_pb2.SetOptionalStopRequest(enabled=True)
            ),
            DONE,
        )

        # Homing, limits, motion mode
        self.assertEqual(
            self.writer.home_axis(linuxcnc_pb2.HomeAxisRequest(joint_number=-1)),
            DONE,
        )
        self.assertEqual(
            self.writer.unhome_axis(linuxcnc_pb2.UnhomeAxisRequest(joint_number=0)),
            DONE,
        )
        self.assertEqual(self.writer.override_limits(), DONE)
        self.assertEqual(
            self.writer.set_motion_mode(
                linuxcnc_pb2.SetMotionModeRequest(
                    motion_mode=motion_pb2.MOTION_MODE_TELEOP
                )
            ),
            DONE,
        )
        self.assertEqual(self.backend.command.history[-1].args, (1,))
        self.assertEqual(
            self.writer.set_min_position_limit(
                linuxcnc_pb2.SetMinPositionLimitRequest(joint_num=0, limit=-50.0)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_max_position_limit(
                linuxcnc_pb2.SetMaxPositionLimitRequest(joint_num=0, limit=50.0)
            ),
            DONE,
        )

        # Jogging
        self.assertEqual(
            self.writer.jog_continuous(
                linuxcnc_pb2.JogContinuousRequest(
                    jog_mode=motion_pb2.JOG_MODE_JOINT,
                    joint_or_axis=1,
                    velocity=25.0,
                )
            ),
            DONE,
        )
        self.assertEqual(
            self.backend.command.history[-1].args, (True, 1, 25.0)
        )
        self.assertEqual(
            self.writer.jog_incremental(
                linuxcnc_pb2.JogIncrementalRequest(
                    jog_mode=motion_pb2.JOG_MODE_AXIS,
                    joint_or_axis=0,
                    velocity=10.0,
                    step_size=0.5,
                )
            ),
            DONE,
        )
        self.assertEqual(
            self.backend.command.history[-1].args, (False, 0, 10.0, 0.5)
        )
        self.assertEqual(
            self.writer.jog_stop(
                linuxcnc_pb2.JogStopRequest(
                    jog_mode=motion_pb2.JOG_MODE_AXIS, joint_or_axis=2
                )
            ),
            DONE,
        )
        self.assertEqual(self.backend.command.history[-1].name, "jog_stop")

        # Overrides, feed, maxvel, adaptive feed
        self.assertEqual(
            self.writer.set_feed_override(
                linuxcnc_pb2.SetFeedOverrideRequest(rate=1.2)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_feed_override_enable(
                linuxcnc_pb2.SetFeedOverrideEnableRequest(enabled=False)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_rapid_override(
                linuxcnc_pb2.SetRapidOverrideRequest(rate=0.5)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_max_velocity(
                linuxcnc_pb2.SetMaxVelocityRequest(velocity=120.0)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_feed_hold(
                linuxcnc_pb2.SetFeedHoldRequest(enabled=True)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_adaptive_feed(
                linuxcnc_pb2.SetAdaptiveFeedRequest(enabled=True)
            ),
            DONE,
        )

        # Spindle (multi-spindle + brake + override enable)
        self.assertEqual(
            self.writer.set_spindle(
                linuxcnc_pb2.SetSpindleRequest(
                    direction=motion_pb2.SPINDLE_DIRECTION_FORWARD,
                    speed=1200.5,
                    spindle=1,
                )
            ),
            DONE,
        )
        self.assertEqual(
            self.backend.command.history[-1].args,
            (self.c.SPINDLE_FORWARD, 1200.5, 1),
        )
        self.assertEqual(
            self.writer.set_spindle(
                linuxcnc_pb2.SetSpindleRequest(
                    direction=motion_pb2.SPINDLE_DIRECTION_STOPPED,
                    spindle=1,
                )
            ),
            DONE,
        )
        self.assertEqual(
            self.backend.command.history[-1].args, (self.c.SPINDLE_OFF, None, 1)
        )
        self.assertEqual(
            self.writer.set_spindle_override(
                linuxcnc_pb2.SetSpindleOverrideRequest(rate=0.9, spindle=1)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_spindle_override_enable(
                linuxcnc_pb2.SetSpindleOverrideEnableRequest(
                    enabled=True, spindle=1
                )
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_spindle_brake(
                linuxcnc_pb2.SetSpindleBrakeRequest(engaged=True, spindle=0)
            ),
            DONE,
        )

        # Coolant, tooling & I/O
        self.assertEqual(
            self.writer.set_flood(linuxcnc_pb2.SetFloodRequest(enabled=True)),
            DONE,
        )
        self.assertEqual(
            self.writer.set_mist(linuxcnc_pb2.SetMistRequest(enabled=False)),
            DONE,
        )
        self.assertEqual(self.writer.load_tool_table(), DONE)
        self.assertEqual(
            self.writer.set_tool_offset(
                linuxcnc_pb2.SetToolOffsetRequest(
                    tool_no=1,
                    z_offset=-12.5,
                    x_offset=3.2,
                    diameter=0.8,
                    front_angle=95.0,
                    back_angle=155.0,
                    orientation=2,
                )
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_digital_output(
                linuxcnc_pb2.SetDigitalOutputRequest(index=2, value=True)
            ),
            DONE,
        )
        self.assertEqual(
            self.writer.set_analog_output(
                linuxcnc_pb2.SetAnalogOutputRequest(index=0, value=3.75)
            ),
            DONE,
        )

    def test_error_and_timeout_mapping(self) -> None:
        self.backend.command.next_result = self.c.RCS_ERROR
        self.assertEqual(
            self.writer.task_abort(), common_pb2.COMMAND_RESULT_ERROR
        )

        self.backend.command.next_result = -1
        with self.assertRaises(CommandTimeoutError):
            self.writer.task_abort()


if __name__ == "__main__":
    unittest.main()
