"""Maps LinuxCNC status snapshots into `linuxcnc.CncStatus` protobuf messages."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from proto.linuxcnc import linuxcnc_pb2
from proto.linuxcnc.status import common_pb2, io_pb2, motion_pb2, task_pb2
from python.backend.interfaces import (
    InvalidArgumentError,
    LinuxCncConstants,
    StatChannel,
    StatSnapshot,
    ToolEntrySnapshot,
)


def _pose_to_position(pose: Sequence[float]) -> common_pb2.Position:
    values = list(pose) + [0.0] * max(0, 9 - len(pose))
    return common_pb2.Position(
        x=float(values[0]),
        y=float(values[1]),
        z=float(values[2]),
        a=float(values[3]),
        b=float(values[4]),
        c=float(values[5]),
        u=float(values[6]),
        v=float(values[7]),
        w=float(values[8]),
    )


class StatusReader:
    """Reads and translates `linuxcnc.stat` snapshots into `CncStatus` messages."""

    def __init__(
        self,
        stat_channel: StatChannel,
        constants: LinuxCncConstants,
    ) -> None:
        self._stat_channel = stat_channel
        self._constants = constants

        self._command_result_map: dict[int, int] = {
            constants.RCS_DONE: common_pb2.COMMAND_RESULT_DONE,
            constants.RCS_EXEC: common_pb2.COMMAND_RESULT_EXEC,
            constants.RCS_ERROR: common_pb2.COMMAND_RESULT_ERROR,
        }
        self._task_mode_map: dict[int, int] = {
            constants.MODE_MANUAL: task_pb2.TASK_MODE_MANUAL,
            constants.MODE_AUTO: task_pb2.TASK_MODE_AUTO,
            constants.MODE_MDI: task_pb2.TASK_MODE_MDI,
        }
        self._task_state_map: dict[int, int] = {
            constants.STATE_ESTOP: task_pb2.TASK_STATE_ESTOP,
            constants.STATE_ESTOP_RESET: task_pb2.TASK_STATE_ESTOP_RESET,
            constants.STATE_OFF: task_pb2.TASK_STATE_OFF,
            constants.STATE_ON: task_pb2.TASK_STATE_ON,
        }
        self._task_exec_state_map: dict[int, int] = {
            constants.EXEC_ERROR: task_pb2.TASK_EXEC_STATE_ERROR,
            constants.EXEC_DONE: task_pb2.TASK_EXEC_STATE_DONE,
            constants.EXEC_WAITING_FOR_MOTION: task_pb2.TASK_EXEC_STATE_WAITING_FOR_MOTION,
            constants.EXEC_WAITING_FOR_MOTION_QUEUE: task_pb2.TASK_EXEC_STATE_WAITING_FOR_MOTION_QUEUE,
            constants.EXEC_WAITING_FOR_IO: task_pb2.TASK_EXEC_STATE_WAITING_FOR_IO,
            constants.EXEC_WAITING_FOR_MOTION_AND_IO: task_pb2.TASK_EXEC_STATE_WAITING_FOR_MOTION_AND_IO,
            constants.EXEC_WAITING_FOR_DELAY: task_pb2.TASK_EXEC_STATE_WAITING_FOR_DELAY,
            constants.EXEC_WAITING_FOR_SYSTEM_CMD: task_pb2.TASK_EXEC_STATE_WAITING_FOR_SYSTEM_CMD,
            constants.EXEC_WAITING_FOR_SPINDLE_ORIENTED: task_pb2.TASK_EXEC_STATE_WAITING_FOR_SPINDLE_ORIENTATION,
        }
        self._interp_state_map: dict[int, int] = {
            constants.INTERP_IDLE: task_pb2.INTERPRETER_STATE_IDLE,
            constants.INTERP_READING: task_pb2.INTERPRETER_STATE_READING,
            constants.INTERP_PAUSED: task_pb2.INTERPRETER_STATE_PAUSED,
            constants.INTERP_WAITING: task_pb2.INTERPRETER_STATE_WAITING,
        }
        self._traj_mode_map: dict[int, int] = {
            constants.TRAJ_MODE_FREE: motion_pb2.TRAJECTORY_MODE_FREE,
            constants.TRAJ_MODE_COORD: motion_pb2.TRAJECTORY_MODE_COORD,
            constants.TRAJ_MODE_TELEOP: motion_pb2.TRAJECTORY_MODE_TELEOP,
        }
        self._length_unit_map: dict[int, int] = {
            constants.CANON_UNITS_INCHES: common_pb2.LENGTH_UNIT_IN,
            constants.CANON_UNITS_MM: common_pb2.LENGTH_UNIT_MM,
            constants.CANON_UNITS_CM: common_pb2.LENGTH_UNIT_CM,
        }
        self._joint_type_map: dict[int, int] = {
            constants.LINEAR: motion_pb2.JOINT_TYPE_LINEAR,
            constants.ANGULAR: motion_pb2.JOINT_TYPE_ANGULAR,
        }
        self._spindle_dir_map: dict[int, int] = {
            0: motion_pb2.SPINDLE_DIRECTION_STOPPED,
            1: motion_pb2.SPINDLE_DIRECTION_FORWARD,
            -1: motion_pb2.SPINDLE_DIRECTION_REVERSE,
        }

    def read_status(self) -> linuxcnc_pb2.CncStatus:
        """Poll LinuxCNC and return a populated `CncStatus` message."""
        snapshot = self._stat_channel.poll_snapshot()
        return self.snapshot_to_proto(snapshot)

    def snapshot_to_proto(self, snap: StatSnapshot) -> linuxcnc_pb2.CncStatus:
        """Convert a `StatSnapshot` to a `CncStatus` protobuf."""
        return linuxcnc_pb2.CncStatus(
            task_status=self._build_task_status(snap),
            io_status=self._build_io_status(snap),
            motion_status=self._build_motion_status(snap),
        )

    def _map_enum(self, mapping: Mapping[int, int], value: int, label: str) -> int:
        if value not in mapping:
            raise InvalidArgumentError(f"Unknown {label} value: {value}")
        return mapping[value]

    def _build_task_status(self, snap: StatSnapshot) -> task_pb2.TaskStatus:
        active_codes = task_pb2.ActiveCodes(
            g_codes=[int(c) for c in snap.gcodes],
            m_codes=[int(c) for c in snap.mcodes],
        )
        return task_pb2.TaskStatus(
            task_mode=self._map_enum(self._task_mode_map, snap.task_mode, "task_mode"),
            task_state=self._map_enum(
                self._task_state_map, snap.task_state, "task_state"
            ),
            exec_state=self._map_enum(
                self._task_exec_state_map, snap.exec_state, "exec_state"
            ),
            interpreter_state=self._map_enum(
                self._interp_state_map, snap.interp_state, "interp_state"
            ),
            subroutine_call_level=snap.call_level,
            motion_line=snap.motion_line,
            current_line=snap.current_line,
            read_line=snap.read_line,
            optional_stop_enabled=snap.optional_stop,
            block_delete_enabled=snap.block_delete,
            digital_input_timeout=snap.input_timeout,
            loaded_file=snap.file,
            command=snap.command,
            g5x_offset=_pose_to_position(snap.g5x_offset),
            g5x_index=snap.g5x_index,
            g92_offset=_pose_to_position(snap.g92_offset),
            rotation_xy=snap.rotation_xy,
            tool_offset=_pose_to_position(snap.tool_offset),
            active_codes=active_codes,
            active_settings=[float(v) for v in snap.settings],
            program_units=self._map_enum(
                self._length_unit_map, snap.program_units, "program_units"
            ),
            interpreter_error_code=snap.interpreter_errcode,
            task_paused=bool(snap.task_paused),
            delay_left=snap.delay_left,
            mdi_input_queue=snap.queued_mdi_commands,
            ini_filename=snap.ini_filename,
            echo_serial_number=snap.echo_serial_number,
            command_state=self._command_result_map.get(
                snap.state, common_pb2.COMMAND_RESULT_UNSPECIFIED
            ),
        )

    def _build_tool_entry(self, entry: ToolEntrySnapshot) -> io_pb2.ToolEntry:
        return io_pb2.ToolEntry(
            id=entry.id,
            offset=_pose_to_position(entry.offset),
            diameter=entry.diameter,
            front_angle=entry.front_angle,
            back_angle=entry.back_angle,
            orientation=entry.orientation,
        )

    def _build_io_status(self, snap: StatSnapshot) -> io_pb2.IoStatus:
        return io_pb2.IoStatus(
            tool_status=io_pb2.ToolStatus(
                pocket_prepared=snap.pocket_prepped,
                tool_in_spindle=snap.tool_in_spindle,
                tool_from_pocket=snap.tool_from_pocket,
                tool_table=[self._build_tool_entry(e) for e in snap.tool_table],
            ),
            coolant_status=io_pb2.CoolantStatus(
                mist=bool(snap.mist),
                flood=bool(snap.flood),
            ),
            aux_status=io_pb2.AuxStatus(estop=bool(snap.estop)),
            lube_status=io_pb2.LubeStatus(
                on=bool(snap.lube),
                level=int(snap.lube_level),
            ),
        )

    def _build_trajectory_status(
        self, snap: StatSnapshot
    ) -> motion_pb2.TrajectoryStatus:
        return motion_pb2.TrajectoryStatus(
            linear_units=snap.linear_units,
            angular_units=snap.angular_units,
            cycle_time=snap.cycle_time,
            joints=snap.joints,
            spindles=snap.spindles,
            axis_mask=snap.axis_mask,
            mode=self._map_enum(
                self._traj_mode_map, snap.motion_mode, "motion_mode"
            ),
            enabled=snap.enabled,
            in_position=snap.inpos,
            queue=snap.queue,
            active_queue=snap.active_queue,
            queue_full=snap.queue_full,
            motion_id=snap.motion_id,
            paused=snap.paused,
            feed_scale=snap.feedrate,
            rapid_scale=snap.rapidrate,
            position=_pose_to_position(snap.position),
            actual_position=_pose_to_position(snap.actual_position),
            velocity=snap.velocity,
            acceleration=snap.acceleration,
            max_velocity=snap.max_velocity,
            max_acceleration=snap.max_acceleration,
            probed_position=_pose_to_position(snap.probed_position),
            probe_tripped=snap.probe_tripped,
            probing=snap.probing,
            probe_val=snap.probe_val,
            kinematics_type=snap.kinematics_type,
            motion_type=snap.motion_type,
            distance_to_go=snap.distance_to_go,
            dtg=_pose_to_position(snap.dtg),
            current_vel=snap.current_vel,
            feed_override_enabled=snap.feed_override_enabled,
            adaptive_feed_enabled=snap.adaptive_feed_enabled,
            feed_hold_enabled=snap.feed_hold_enabled,
        )

    def _build_joint_status(self, joint: Mapping[str, Any]) -> motion_pb2.JointStatus:
        raw_type = int(joint.get("jointType", 0))
        joint_type = self._joint_type_map.get(
            raw_type, motion_pb2.JOINT_TYPE_UNSPECIFIED
        )
        return motion_pb2.JointStatus(
            joint_type=joint_type,
            units=float(joint.get("units", 0.0)),
            backlash=float(joint.get("backlash", 0.0)),
            min_position_limit=float(joint.get("min_position_limit", 0.0)),
            max_position_limit=float(joint.get("max_position_limit", 0.0)),
            min_following_error=float(joint.get("min_ferror", 0.0)),
            max_following_error=float(joint.get("max_ferror", 0.0)),
            current_following_error=float(joint.get("ferror_current", 0.0)),
            current_following_error_high_mark=float(
                joint.get("ferror_highmark", 0.0)
            ),
            commanded_output_position=float(joint.get("output", 0.0)),
            current_input_position=float(joint.get("input", 0.0)),
            current_velocity=float(joint.get("velocity", 0.0)),
            in_position=bool(joint.get("inpos", False)),
            homing=bool(joint.get("homing", False)),
            homed=bool(joint.get("homed", False)),
            amp_fault=bool(joint.get("fault", False)),
            enabled=bool(joint.get("enabled", False)),
            min_soft_limit_exceeded=bool(joint.get("min_soft_limit", False)),
            max_soft_limit_exceeded=bool(joint.get("max_soft_limit", False)),
            min_hard_limit_exceeded=bool(joint.get("min_hard_limit", False)),
            max_hard_limit_exceeded=bool(joint.get("max_hard_limit", False)),
            overriding_limits=bool(joint.get("override_limits", False)),
        )

    def _build_axis_status(self, axis: Mapping[str, Any]) -> motion_pb2.AxisStatus:
        return motion_pb2.AxisStatus(
            min_position_limit=float(axis.get("min_position_limit", 0.0)),
            max_position_limit=float(axis.get("max_position_limit", 0.0)),
            velocity=float(axis.get("velocity", 0.0)),
        )

    def _build_spindle_status(
        self, spindle: Mapping[str, Any]
    ) -> motion_pb2.SpindleStatus:
        raw_dir = int(spindle.get("direction", 0))
        direction = self._spindle_dir_map.get(
            raw_dir, motion_pb2.SPINDLE_DIRECTION_UNSPECIFIED
        )
        return motion_pb2.SpindleStatus(
            speed=float(spindle.get("speed", 0.0)),
            override=float(spindle.get("override", 0.0)),
            direction=direction,
            brake=bool(spindle.get("brake", 0)),
            enabled=bool(spindle.get("enabled", False)),
            orient_state=int(spindle.get("orient_state", 0)),
            orient_fault=int(spindle.get("orient_fault", 0)),
            override_enabled=bool(spindle.get("override_enabled", False)),
            homed=bool(spindle.get("homed", False)),
        )

    def _build_motion_status(self, snap: StatSnapshot) -> motion_pb2.MotionStatus:
        return motion_pb2.MotionStatus(
            trajectory_status=self._build_trajectory_status(snap),
            joint_status=[self._build_joint_status(j) for j in snap.joint],
            axis_status=[self._build_axis_status(a) for a in snap.axis],
            spindle_status=[self._build_spindle_status(s) for s in snap.spindle],
            synch_di=[int(v) for v in snap.din],
            synch_do=[int(v) for v in snap.dout],
            analog_input=[float(v) for v in snap.ain],
            analog_output=[float(v) for v in snap.aout],
            misc_error=[int(v) for v in snap.misc_error],
            debug=snap.debug,
            num_extra_joints=snap.num_extrajoints,
        )
