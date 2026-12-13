"""Translates LinuxCNC gRPC command requests to `linuxcnc.command` operations."""

from __future__ import annotations

import logging

from proto.linuxcnc import linuxcnc_pb2
from proto.linuxcnc.status import common_pb2, motion_pb2, task_pb2
from python.backend.interfaces import (
    CommandChannel,
    InvalidArgumentError,
    LinuxCncConstants,
)

logger = logging.getLogger(__name__)


class CommandWriter:
    """Executes validated gRPC commands against a `CommandChannel`."""

    def __init__(
        self,
        command_channel: CommandChannel,
        constants: LinuxCncConstants,
        command_timeout: float = 5.0,
    ) -> None:
        self._cmd = command_channel
        self._constants = constants
        self._timeout = command_timeout

        self._result_map: dict[int, int] = {
            constants.RCS_DONE: common_pb2.COMMAND_RESULT_DONE,
            constants.RCS_EXEC: common_pb2.COMMAND_RESULT_EXEC,
            constants.RCS_ERROR: common_pb2.COMMAND_RESULT_ERROR,
        }
        self._task_mode_map: dict[int, int] = {
            task_pb2.TASK_MODE_MANUAL: constants.MODE_MANUAL,
            task_pb2.TASK_MODE_AUTO: constants.MODE_AUTO,
            task_pb2.TASK_MODE_MDI: constants.MODE_MDI,
        }
        self._task_state_map: dict[int, int] = {
            task_pb2.TASK_STATE_ESTOP: constants.STATE_ESTOP,
            task_pb2.TASK_STATE_ESTOP_RESET: constants.STATE_ESTOP_RESET,
            task_pb2.TASK_STATE_OFF: constants.STATE_OFF,
            task_pb2.TASK_STATE_ON: constants.STATE_ON,
        }
        self._motion_mode_map: dict[int, int] = {
            motion_pb2.MOTION_MODE_JOINT: 0,
            motion_pb2.MOTION_MODE_TELEOP: 1,
        }
        self._jog_mode_map: dict[int, bool] = {
            motion_pb2.JOG_MODE_AXIS: False,
            motion_pb2.JOG_MODE_JOINT: True,
        }
        self._auto_mode_map: dict[int, int] = {
            task_pb2.AUTO_MODE_RUN: constants.AUTO_RUN,
            task_pb2.AUTO_MODE_PAUSE: constants.AUTO_PAUSE,
            task_pb2.AUTO_MODE_RESUME: constants.AUTO_RESUME,
            task_pb2.AUTO_MODE_STEP: constants.AUTO_STEP,
            task_pb2.AUTO_MODE_REVERSE: constants.AUTO_REVERSE,
            task_pb2.AUTO_MODE_FORWARD: constants.AUTO_FORWARD,
        }
        self._spindle_dir_map: dict[int, int] = {
            motion_pb2.SPINDLE_DIRECTION_STOPPED: constants.SPINDLE_OFF,
            motion_pb2.SPINDLE_DIRECTION_FORWARD: constants.SPINDLE_FORWARD,
            motion_pb2.SPINDLE_DIRECTION_REVERSE: constants.SPINDLE_REVERSE,
        }

    def _to_command_result(self, rcs_status: int) -> int:
        if rcs_status in self._result_map:
            return self._result_map[rcs_status]
        logger.warning("Unexpected LinuxCNC RCS command status: %s", rcs_status)
        return common_pb2.COMMAND_RESULT_ERROR

    def _resolve_jog_mode(self, jog_mode: int) -> bool:
        if jog_mode not in self._jog_mode_map:
            raise InvalidArgumentError(
                f"Invalid or unspecified jog_mode value: {jog_mode}"
            )
        return self._jog_mode_map[jog_mode]

    # ---- Task, mode & program ----

    def set_task_mode(self, request: linuxcnc_pb2.SetTaskModeRequest) -> int:
        if request.task_mode not in self._task_mode_map:
            raise InvalidArgumentError(
                f"Invalid or unspecified task_mode value: {request.task_mode}"
            )
        return self._to_command_result(
            self._cmd.mode(self._task_mode_map[request.task_mode], self._timeout)
        )

    def set_task_state(self, request: linuxcnc_pb2.SetTaskStateRequest) -> int:
        if request.task_state not in self._task_state_map:
            raise InvalidArgumentError(
                f"Invalid or unspecified task_state value: {request.task_state}"
            )
        return self._to_command_result(
            self._cmd.state(self._task_state_map[request.task_state], self._timeout)
        )

    def task_abort(self) -> int:
        return self._to_command_result(self._cmd.abort(self._timeout))

    def reset_interpreter(self) -> int:
        return self._to_command_result(self._cmd.reset_interpreter(self._timeout))

    def load_task_plan(self, request: linuxcnc_pb2.LoadTaskPlanRequest) -> int:
        if not request.file_name.strip():
            raise InvalidArgumentError(
                "LoadTaskPlanRequest.file_name must be non-empty."
            )
        return self._to_command_result(
            self._cmd.program_open(request.file_name, self._timeout)
        )

    def send_mdi_command(self, request: linuxcnc_pb2.SendMdiCommandRequest) -> int:
        if not request.command.strip():
            raise InvalidArgumentError(
                "SendMdiCommandRequest.command must be non-empty."
            )
        return self._to_command_result(self._cmd.mdi(request.command, self._timeout))

    def set_auto(self, request: linuxcnc_pb2.SetAutoRequest) -> int:
        if request.auto_mode not in self._auto_mode_map:
            raise InvalidArgumentError(
                f"Invalid or unspecified auto_mode value: {request.auto_mode}"
            )
        lc_mode = self._auto_mode_map[request.auto_mode]
        from_line = (
            request.from_line if request.auto_mode == task_pb2.AUTO_MODE_RUN else None
        )
        return self._to_command_result(
            self._cmd.auto(lc_mode, from_line, self._timeout)
        )

    def set_block_delete(self, request: linuxcnc_pb2.SetBlockDeleteRequest) -> int:
        return self._to_command_result(
            self._cmd.set_block_delete(request.enabled, self._timeout)
        )

    def set_optional_stop(self, request: linuxcnc_pb2.SetOptionalStopRequest) -> int:
        return self._to_command_result(
            self._cmd.set_optional_stop(request.enabled, self._timeout)
        )

    # ---- Homing, limits & motion mode ----

    def home_axis(self, request: linuxcnc_pb2.HomeAxisRequest) -> int:
        return self._to_command_result(
            self._cmd.home(request.joint_number, self._timeout)
        )

    def unhome_axis(self, request: linuxcnc_pb2.UnhomeAxisRequest) -> int:
        return self._to_command_result(
            self._cmd.unhome(request.joint_number, self._timeout)
        )

    def override_limits(self) -> int:
        return self._to_command_result(self._cmd.override_limits(self._timeout))

    def set_motion_mode(self, request: linuxcnc_pb2.SetMotionModeRequest) -> int:
        if request.motion_mode not in self._motion_mode_map:
            raise InvalidArgumentError(
                f"Invalid or unspecified motion_mode value: {request.motion_mode}"
            )
        return self._to_command_result(
            self._cmd.teleop_enable(
                self._motion_mode_map[request.motion_mode], self._timeout
            )
        )

    def set_min_position_limit(
        self, request: linuxcnc_pb2.SetMinPositionLimitRequest
    ) -> int:
        return self._to_command_result(
            self._cmd.set_min_limit(request.joint_num, request.limit, self._timeout)
        )

    def set_max_position_limit(
        self, request: linuxcnc_pb2.SetMaxPositionLimitRequest
    ) -> int:
        return self._to_command_result(
            self._cmd.set_max_limit(request.joint_num, request.limit, self._timeout)
        )

    # ---- Jogging ----

    def jog_continuous(self, request: linuxcnc_pb2.JogContinuousRequest) -> int:
        joint_mode = self._resolve_jog_mode(request.jog_mode)
        return self._to_command_result(
            self._cmd.jog_continuous(
                joint_mode,
                request.joint_or_axis,
                request.velocity,
                self._timeout,
            )
        )

    def jog_incremental(self, request: linuxcnc_pb2.JogIncrementalRequest) -> int:
        joint_mode = self._resolve_jog_mode(request.jog_mode)
        return self._to_command_result(
            self._cmd.jog_incremental(
                joint_mode,
                request.joint_or_axis,
                request.velocity,
                request.step_size,
                self._timeout,
            )
        )

    def jog_stop(self, request: linuxcnc_pb2.JogStopRequest) -> int:
        joint_mode = self._resolve_jog_mode(request.jog_mode)
        return self._to_command_result(
            self._cmd.jog_stop(joint_mode, request.joint_or_axis, self._timeout)
        )

    # ---- Overrides, feed & velocity ----

    def set_feed_override(self, request: linuxcnc_pb2.SetFeedOverrideRequest) -> int:
        return self._to_command_result(
            self._cmd.feedrate(request.rate, self._timeout)
        )

    def set_feed_override_enable(
        self, request: linuxcnc_pb2.SetFeedOverrideEnableRequest
    ) -> int:
        return self._to_command_result(
            self._cmd.set_feed_override(request.enabled, self._timeout)
        )

    def set_rapid_override(self, request: linuxcnc_pb2.SetRapidOverrideRequest) -> int:
        return self._to_command_result(
            self._cmd.rapidrate(request.rate, self._timeout)
        )

    def set_max_velocity(self, request: linuxcnc_pb2.SetMaxVelocityRequest) -> int:
        if request.velocity < 0.0:
            raise InvalidArgumentError("SetMaxVelocityRequest.velocity must be >= 0.")
        return self._to_command_result(
            self._cmd.maxvel(request.velocity, self._timeout)
        )

    def set_feed_hold(self, request: linuxcnc_pb2.SetFeedHoldRequest) -> int:
        return self._to_command_result(
            self._cmd.set_feed_hold(request.enabled, self._timeout)
        )

    def set_adaptive_feed(self, request: linuxcnc_pb2.SetAdaptiveFeedRequest) -> int:
        return self._to_command_result(
            self._cmd.set_adaptive_feed(request.enabled, self._timeout)
        )

    # ---- Spindle ----

    def set_spindle(self, request: linuxcnc_pb2.SetSpindleRequest) -> int:
        if request.direction not in self._spindle_dir_map:
            raise InvalidArgumentError(
                f"Invalid or unspecified spindle direction: {request.direction}"
            )
        lc_dir = self._spindle_dir_map[request.direction]
        speed = (
            None
            if lc_dir == self._constants.SPINDLE_OFF
            else abs(float(request.speed))
        )
        return self._to_command_result(
            self._cmd.spindle(lc_dir, speed, request.spindle, self._timeout)
        )

    def set_spindle_override(
        self, request: linuxcnc_pb2.SetSpindleOverrideRequest
    ) -> int:
        return self._to_command_result(
            self._cmd.spindleoverride(request.rate, request.spindle, self._timeout)
        )

    def set_spindle_override_enable(
        self, request: linuxcnc_pb2.SetSpindleOverrideEnableRequest
    ) -> int:
        return self._to_command_result(
            self._cmd.set_spindle_override(
                request.enabled, request.spindle, self._timeout
            )
        )

    def set_spindle_brake(self, request: linuxcnc_pb2.SetSpindleBrakeRequest) -> int:
        return self._to_command_result(
            self._cmd.brake(request.engaged, request.spindle, self._timeout)
        )

    # ---- Coolant, tooling & I/O ----

    def set_flood(self, request: linuxcnc_pb2.SetFloodRequest) -> int:
        state = (
            self._constants.FLOOD_ON
            if request.enabled
            else self._constants.FLOOD_OFF
        )
        return self._to_command_result(self._cmd.flood(state, self._timeout))

    def set_mist(self, request: linuxcnc_pb2.SetMistRequest) -> int:
        state = (
            self._constants.MIST_ON
            if request.enabled
            else self._constants.MIST_OFF
        )
        return self._to_command_result(self._cmd.mist(state, self._timeout))

    def load_tool_table(self) -> int:
        return self._to_command_result(self._cmd.load_tool_table(self._timeout))

    def set_tool_offset(self, request: linuxcnc_pb2.SetToolOffsetRequest) -> int:
        return self._to_command_result(
            self._cmd.tool_offset(
                request.tool_no,
                request.z_offset,
                request.x_offset,
                request.diameter,
                request.front_angle,
                request.back_angle,
                request.orientation,
                self._timeout,
            )
        )

    def set_digital_output(
        self, request: linuxcnc_pb2.SetDigitalOutputRequest
    ) -> int:
        return self._to_command_result(
            self._cmd.set_digital_output(request.index, request.value, self._timeout)
        )

    def set_analog_output(
        self, request: linuxcnc_pb2.SetAnalogOutputRequest
    ) -> int:
        return self._to_command_result(
            self._cmd.set_analog_output(request.index, request.value, self._timeout)
        )
