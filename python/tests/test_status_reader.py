"""Unit tests for `StatusReader` against the cleaned-up proto schema."""

import unittest

from proto.linuxcnc.status import common_pb2, motion_pb2, task_pb2
from python.backend.fake_backend import FakeBackend
from python.backend.interfaces import (
    InvalidArgumentError,
    StatSnapshot,
    ToolEntrySnapshot,
)
from python.reader.status_reader import StatusReader


class StatusReaderTest(unittest.TestCase):
    def test_full_status_mapping_and_regressions(self) -> None:
        backend = FakeBackend()
        c = backend.constants
        snapshot = StatSnapshot(
            echo_serial_number=99,
            state=c.RCS_DONE,
            # Task
            task_mode=c.MODE_MDI,
            task_state=c.STATE_ON,
            exec_state=c.EXEC_WAITING_FOR_MOTION,
            interp_state=c.INTERP_READING,
            call_level=2,
            motion_line=10,
            current_line=12,
            read_line=15,
            optional_stop=True,
            block_delete=True,
            input_timeout=True,
            file="/nc/part.ngc",
            command="G1 X10 F100",
            g5x_offset=(1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0),
            g5x_index=2,
            g92_offset=(0.1, 0.2, 0.3, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            rotation_xy=45.0,
            tool_offset=(0.0, 0.0, 50.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            gcodes=(10, 210, 900),
            mcodes=(3, 8),
            settings=(12.0, 100.0, 1500.0),
            program_units=c.CANON_UNITS_MM,
            interpreter_errcode=0,
            task_paused=1,
            delay_left=1.25,
            queued_mdi_commands=3,
            ini_filename="/configs/lathe.ini",
            # IO (with tool_table & tool_from_pocket != tool_in_spindle)
            pocket_prepped=4,
            tool_in_spindle=7,
            tool_from_pocket=2,
            tool_table=(
                ToolEntrySnapshot(
                    id=1,
                    offset=(1.5, 0.0, -20.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
                    diameter=0.8,
                    front_angle=95.0,
                    back_angle=155.0,
                    orientation=2,
                ),
            ),
            mist=1,
            flood=0,
            estop=0,
            lube=1,
            lube_level=1,
            # Trajectory (feed_override_enabled != feed_hold_enabled)
            linear_units=1.0,
            angular_units=1.0,
            cycle_time=0.001,
            joints=2,
            spindles=1,
            axis_mask=5,
            motion_mode=c.TRAJ_MODE_TELEOP,
            enabled=True,
            inpos=False,
            queue=5,
            active_queue=2,
            queue_full=False,
            motion_id=42,
            paused=False,
            feedrate=1.2,
            rapidrate=0.8,
            position=(10.0, 0.0, 30.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            actual_position=(9.9, 0.0, 29.9, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            velocity=5.5,
            acceleration=50.0,
            max_velocity=100.0,
            max_acceleration=200.0,
            probed_position=(1.0, 0.0, -2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            probe_tripped=True,
            probing=False,
            probe_val=1,
            kinematics_type=1,
            motion_type=2,
            distance_to_go=4.5,
            dtg=(4.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            current_vel=3.2,
            feed_override_enabled=True,
            adaptive_feed_enabled=True,
            feed_hold_enabled=False,
            # Motion arrays (tests BOTH linear and angular joint types)
            joint=(
                {
                    "jointType": c.LINEAR,
                    "units": 1.0,
                    "backlash": 0.01,
                    "min_position_limit": -100.0,
                    "max_position_limit": 100.0,
                    "min_ferror": 0.001,
                    "max_ferror": 0.05,
                    "ferror_current": 0.002,
                    "ferror_highmark": 0.004,
                    "output": 10.0,
                    "input": 9.998,
                    "velocity": 5.0,
                    "inpos": False,
                    "homing": False,
                    "homed": True,
                    "fault": False,
                    "enabled": True,
                    "min_soft_limit": False,
                    "max_soft_limit": True,
                    "min_hard_limit": True,
                    "max_hard_limit": False,
                    "override_limits": True,
                },
                {"jointType": c.ANGULAR},
            ),
            axis=(
                {
                    "min_position_limit": -200.0,
                    "max_position_limit": 200.0,
                    "velocity": 5.0,
                },
            ),
            spindle=(
                {
                    "speed": 1500.0,
                    "override": 1.1,
                    "direction": -1,
                    "brake": 1,
                    "enabled": True,
                    "orient_state": 0,
                    "orient_fault": 0,
                    "override_enabled": True,
                    "homed": True,
                },
            ),
            din=(1, 0),
            dout=(0, 1),
            ain=(3.3,),
            aout=(1.5,),
            misc_error=(0,),
            debug=16,
            num_extrajoints=1,
        )
        backend.stat.set_snapshot(snapshot)

        reader = StatusReader(backend.stat, c)
        status = reader.read_status()

        # Task assertions
        t = status.task_status
        self.assertEqual(t.task_mode, task_pb2.TASK_MODE_MDI)
        self.assertEqual(t.task_state, task_pb2.TASK_STATE_ON)
        self.assertEqual(t.exec_state, task_pb2.TASK_EXEC_STATE_WAITING_FOR_MOTION)
        self.assertEqual(t.interpreter_state, task_pb2.INTERPRETER_STATE_READING)
        self.assertEqual(t.subroutine_call_level, 2)
        self.assertEqual(t.motion_line, 10)
        self.assertEqual(t.current_line, 12)
        self.assertEqual(t.read_line, 15)
        self.assertTrue(t.optional_stop_enabled)
        self.assertTrue(t.block_delete_enabled)
        self.assertTrue(t.digital_input_timeout)
        self.assertEqual(t.loaded_file, "/nc/part.ngc")
        self.assertEqual(t.command, "G1 X10 F100")
        self.assertEqual(t.g5x_offset.x, 1.0)
        self.assertEqual(t.g5x_offset.w, 9.0)
        self.assertEqual(t.g5x_index, 2)
        self.assertAlmostEqual(t.g92_offset.y, 0.2)
        self.assertAlmostEqual(t.rotation_xy, 45.0)
        self.assertAlmostEqual(t.tool_offset.z, 50.5)
        self.assertEqual(list(t.active_codes.g_codes), [10, 210, 900])
        self.assertEqual(list(t.active_codes.m_codes), [3, 8])
        self.assertEqual(list(t.active_settings), [12.0, 100.0, 1500.0])
        self.assertEqual(t.program_units, common_pb2.LENGTH_UNIT_MM)
        self.assertEqual(t.interpreter_error_code, 0)
        self.assertTrue(t.task_paused)
        self.assertAlmostEqual(t.delay_left, 1.25)
        self.assertEqual(t.mdi_input_queue, 3)
        self.assertEqual(t.ini_filename, "/configs/lathe.ini")
        self.assertEqual(t.echo_serial_number, 99)
        self.assertEqual(t.command_state, common_pb2.COMMAND_RESULT_DONE)

        # IO & tool table assertions
        io = status.io_status
        self.assertEqual(io.tool_status.pocket_prepared, 4)
        self.assertEqual(io.tool_status.tool_in_spindle, 7)
        self.assertEqual(io.tool_status.tool_from_pocket, 2)
        self.assertEqual(len(io.tool_status.tool_table), 1)
        tool1 = io.tool_status.tool_table[0]
        self.assertEqual(tool1.id, 1)
        self.assertAlmostEqual(tool1.offset.x, 1.5)
        self.assertAlmostEqual(tool1.offset.z, -20.0)
        self.assertEqual(tool1.orientation, 2)
        self.assertTrue(io.coolant_status.mist)
        self.assertFalse(io.coolant_status.flood)
        self.assertFalse(io.aux_status.estop)
        self.assertTrue(io.lube_status.on)
        self.assertEqual(io.lube_status.level, 1)

        # Trajectory assertions
        traj = status.motion_status.trajectory_status
        self.assertEqual(traj.mode, motion_pb2.TRAJECTORY_MODE_TELEOP)
        self.assertEqual(traj.motion_id, 42)
        self.assertAlmostEqual(traj.feed_scale, 1.2)
        self.assertAlmostEqual(traj.rapid_scale, 0.8)
        self.assertEqual(traj.probe_val, 1)
        self.assertTrue(traj.feed_override_enabled)
        self.assertTrue(traj.adaptive_feed_enabled)
        self.assertFalse(traj.feed_hold_enabled)

        # Joint, axis, spindle assertions
        self.assertEqual(len(status.motion_status.joint_status), 2)
        j0, j1 = status.motion_status.joint_status
        self.assertEqual(j0.joint_type, motion_pb2.JOINT_TYPE_LINEAR)
        self.assertEqual(j1.joint_type, motion_pb2.JOINT_TYPE_ANGULAR)
        self.assertTrue(j0.homed)
        self.assertTrue(j0.max_soft_limit_exceeded)
        self.assertTrue(j0.min_hard_limit_exceeded)
        self.assertFalse(j0.max_hard_limit_exceeded)
        self.assertTrue(j0.overriding_limits)

        self.assertEqual(len(status.motion_status.spindle_status), 1)
        sp0 = status.motion_status.spindle_status[0]
        self.assertEqual(sp0.speed, 1500.0)
        self.assertAlmostEqual(sp0.override, 1.1)
        self.assertEqual(sp0.direction, motion_pb2.SPINDLE_DIRECTION_REVERSE)
        self.assertTrue(sp0.brake)
        self.assertTrue(sp0.override_enabled)

    def test_unknown_enum_raises_invalid_argument(self) -> None:
        backend = FakeBackend()
        reader = StatusReader(backend.stat, backend.constants)
        with self.assertRaises(InvalidArgumentError):
            reader.snapshot_to_proto(StatSnapshot(program_units=999))


if __name__ == "__main__":
    unittest.main()
