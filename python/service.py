"""gRPC servicer implementation for `linuxcnc.LinuxCnc`."""

from __future__ import annotations

import logging
import queue
import threading
from typing import Callable, Iterator, TypeVar

import grpc

from proto.linuxcnc import linuxcnc_pb2, linuxcnc_pb2_grpc
from proto.linuxcnc.hal import component_pb2, pin_pb2
from proto.linuxcnc.preview import scene_2d_pb2
from proto.linuxcnc.status import message_pb2
from python.backend.interfaces import (
    AlreadyExistsError,
    BackendUnavailableError,
    CommandTimeoutError,
    FailedPreconditionError,
    IniChannel,
    InvalidArgumentError,
    NotFoundError,
)
from python.hal.hal_handler import HalHandler
from python.preview.gcode_previewer import GCodePreviewer
from python.reader.error_reader import ErrorBroadcaster, ErrorReader
from python.reader.status_reader import StatusReader
from python.writer.command_writer import CommandWriter

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

_DEFAULT_STATUS_INTERVAL_MS = 100
_MIN_STATUS_INTERVAL_MS = 20
_MAX_STATUS_INTERVAL_MS = 10_000

_EXCEPTION_STATUS_MAP: tuple[tuple[type[Exception], grpc.StatusCode], ...] = (
    (InvalidArgumentError, grpc.StatusCode.INVALID_ARGUMENT),
    (AlreadyExistsError, grpc.StatusCode.ALREADY_EXISTS),
    (NotFoundError, grpc.StatusCode.NOT_FOUND),
    (FailedPreconditionError, grpc.StatusCode.FAILED_PRECONDITION),
    (CommandTimeoutError, grpc.StatusCode.DEADLINE_EXCEEDED),
    (BackendUnavailableError, grpc.StatusCode.UNAVAILABLE),
)


class LinuxCncServicer(linuxcnc_pb2_grpc.LinuxCncServicer):
    """Implements all 48 RPCs of the `linuxcnc.LinuxCnc` gRPC service."""

    def __init__(
        self,
        status_reader: StatusReader,
        error_reader: ErrorReader,
        error_broadcaster: ErrorBroadcaster,
        ini_channel: IniChannel,
        command_writer: CommandWriter,
        hal_handler: HalHandler,
        gcode_previewer: GCodePreviewer | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self._status_reader = status_reader
        self._error_reader = error_reader
        self._error_broadcaster = error_broadcaster
        self._ini_channel = ini_channel
        self._command_writer = command_writer
        self._hal_handler = hal_handler
        self._gcode_previewer = gcode_previewer or GCodePreviewer(ini_channel)
        self._stop_event = stop_event or threading.Event()

    def _abort_for_exception(
        self, context: grpc.ServicerContext, exc: Exception
    ) -> None:
        for exc_type, status_code in _EXCEPTION_STATUS_MAP:
            if isinstance(exc, exc_type):
                logger.debug("RPC error (%s): %s", status_code.name, exc)
                context.abort(status_code, str(exc))
                return
        logger.exception("Unhandled error while servicing gRPC request")
        context.abort(grpc.StatusCode.INTERNAL, f"Internal error: {exc}")

    def _call(
        self,
        context: grpc.ServicerContext,
        fn: Callable[[], _T],
        fallback: Callable[[], _T],
    ) -> _T:
        try:
            return fn()
        except Exception as exc:
            self._abort_for_exception(context, exc)
            return fallback()

    def _command_call(
        self,
        context: grpc.ServicerContext,
        fn: Callable[[], int],
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._call(
            context,
            lambda: linuxcnc_pb2.SendCommandResponse(result=fn()),
            linuxcnc_pb2.SendCommandResponse,
        )

    # ---- Status ----

    def ReadStatus(
        self,
        request: linuxcnc_pb2.ReadStatusRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.CncStatus:
        del request
        return self._call(
            context,
            self._status_reader.read_status,
            linuxcnc_pb2.CncStatus,
        )

    def StreamStatus(
        self,
        request: linuxcnc_pb2.StreamStatusRequest,
        context: grpc.ServicerContext,
    ) -> Iterator[linuxcnc_pb2.CncStatus]:
        interval_ms = request.interval_ms or _DEFAULT_STATUS_INTERVAL_MS
        clamped_ms = max(
            _MIN_STATUS_INTERVAL_MS, min(_MAX_STATUS_INTERVAL_MS, interval_ms)
        )
        interval_s = clamped_ms / 1000.0

        client_done = threading.Event()
        context.add_callback(client_done.set)

        while context.is_active() and not self._stop_event.is_set():
            try:
                status = self._status_reader.read_status()
            except Exception as exc:
                self._abort_for_exception(context, exc)
                return
            yield status
            if client_done.wait(timeout=interval_s):
                break

    # ---- Error & operator messages ----

    def ReadError(
        self,
        request: linuxcnc_pb2.ReadErrorRequest,
        context: grpc.ServicerContext,
    ) -> message_pb2.SystemMessage:
        del request
        return self._call(
            context,
            self._error_reader.read_error,
            message_pb2.SystemMessage,
        )

    def StreamErrors(
        self,
        request: linuxcnc_pb2.StreamErrorsRequest,
        context: grpc.ServicerContext,
    ) -> Iterator[message_pb2.SystemMessage]:
        del request
        sub_queue = self._error_broadcaster.subscribe()

        def _wake_subscriber() -> None:
            try:
                sub_queue.put_nowait(None)
            except queue.Full:
                pass

        context.add_callback(_wake_subscriber)
        try:
            while context.is_active() and not self._stop_event.is_set():
                try:
                    msg = sub_queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                if msg is None:
                    break
                yield msg
        finally:
            self._error_broadcaster.unsubscribe(sub_queue)

    # ---- INI configuration ----

    def GetIniValue(
        self,
        request: linuxcnc_pb2.GetIniValueRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.GetIniValueResponse:
        def _lookup() -> linuxcnc_pb2.GetIniValueResponse:
            section = request.section.strip()
            key = request.key.strip()
            if not section or not key:
                raise InvalidArgumentError(
                    "GetIniValueRequest requires non-empty section and key."
                )
            values = self._ini_channel.findall(section, key)
            if not values:
                return linuxcnc_pb2.GetIniValueResponse(found=False)
            return linuxcnc_pb2.GetIniValueResponse(
                found=True,
                value=values[0],
                values=values,
            )

        return self._call(context, _lookup, linuxcnc_pb2.GetIniValueResponse)

    # ---- HAL ----

    def GetComponents(
        self,
        request: linuxcnc_pb2.GetComponentsRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.GetComponentsResponse:
        del request
        return self._call(
            context,
            lambda: linuxcnc_pb2.GetComponentsResponse(
                components=self._hal_handler.get_components()
            ),
            linuxcnc_pb2.GetComponentsResponse,
        )

    def CreateComponent(
        self,
        request: linuxcnc_pb2.CreateComponentRequest,
        context: grpc.ServicerContext,
    ) -> component_pb2.HalComponent:
        return self._call(
            context,
            lambda: self._hal_handler.create_component(request),
            component_pb2.HalComponent,
        )

    def ReadyComponent(
        self,
        request: linuxcnc_pb2.ReadyComponentRequest,
        context: grpc.ServicerContext,
    ) -> component_pb2.HalComponent:
        return self._call(
            context,
            lambda: self._hal_handler.ready_component(request),
            component_pb2.HalComponent,
        )

    def UnreadyComponent(
        self,
        request: linuxcnc_pb2.UnreadyComponentRequest,
        context: grpc.ServicerContext,
    ) -> component_pb2.HalComponent:
        return self._call(
            context,
            lambda: self._hal_handler.unready_component(request),
            component_pb2.HalComponent,
        )

    def DeleteComponent(
        self,
        request: linuxcnc_pb2.DeleteComponentRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.DeleteComponentResponse:
        def _delete() -> linuxcnc_pb2.DeleteComponentResponse:
            self._hal_handler.delete_component(request)
            return linuxcnc_pb2.DeleteComponentResponse()

        return self._call(context, _delete, linuxcnc_pb2.DeleteComponentResponse)

    def GetPins(
        self,
        request: linuxcnc_pb2.GetPinsRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.GetPinsResponse:
        return self._call(
            context,
            lambda: linuxcnc_pb2.GetPinsResponse(
                pins=self._hal_handler.get_pins(request)
            ),
            linuxcnc_pb2.GetPinsResponse,
        )

    def CreatePin(
        self,
        request: linuxcnc_pb2.CreatePinRequest,
        context: grpc.ServicerContext,
    ) -> pin_pb2.HalPin:
        return self._call(
            context,
            lambda: self._hal_handler.create_pin(request),
            pin_pb2.HalPin,
        )

    def GetPinValue(
        self,
        request: linuxcnc_pb2.GetPinValueRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.GetPinValueResponse:
        return self._call(
            context,
            lambda: linuxcnc_pb2.GetPinValueResponse(
                value=self._hal_handler.get_pin_value(request)
            ),
            linuxcnc_pb2.GetPinValueResponse,
        )

    def SetPinValue(
        self,
        request: linuxcnc_pb2.SetPinValueRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SetPinValueResponse:
        def _set() -> linuxcnc_pb2.SetPinValueResponse:
            self._hal_handler.set_pin_value(request)
            return linuxcnc_pb2.SetPinValueResponse()

        return self._call(context, _set, linuxcnc_pb2.SetPinValueResponse)

    # ---- Task, mode & program commands ----

    def SetTaskMode(
        self,
        request: linuxcnc_pb2.SetTaskModeRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_task_mode(request)
        )

    def SetTaskState(
        self,
        request: linuxcnc_pb2.SetTaskStateRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_task_state(request)
        )

    def TaskAbort(
        self,
        request: linuxcnc_pb2.TaskAbortRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        del request
        return self._command_call(context, self._command_writer.task_abort)

    def ResetInterpreter(
        self,
        request: linuxcnc_pb2.ResetInterpreterRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        del request
        return self._command_call(context, self._command_writer.reset_interpreter)

    def LoadTaskPlan(
        self,
        request: linuxcnc_pb2.LoadTaskPlanRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.load_task_plan(request)
        )

    def SendMdiCommand(
        self,
        request: linuxcnc_pb2.SendMdiCommandRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.send_mdi_command(request)
        )

    def SetAuto(
        self,
        request: linuxcnc_pb2.SetAutoRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_auto(request)
        )

    def SetBlockDelete(
        self,
        request: linuxcnc_pb2.SetBlockDeleteRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_block_delete(request)
        )

    def SetOptionalStop(
        self,
        request: linuxcnc_pb2.SetOptionalStopRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_optional_stop(request)
        )

    # ---- Homing, limits & motion mode ----

    def HomeAxis(
        self,
        request: linuxcnc_pb2.HomeAxisRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.home_axis(request)
        )

    def UnhomeAxis(
        self,
        request: linuxcnc_pb2.UnhomeAxisRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.unhome_axis(request)
        )

    def OverrideLimits(
        self,
        request: linuxcnc_pb2.OverrideLimitsRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        del request
        return self._command_call(context, self._command_writer.override_limits)

    def SetMotionMode(
        self,
        request: linuxcnc_pb2.SetMotionModeRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_motion_mode(request)
        )

    def SetMinPositionLimit(
        self,
        request: linuxcnc_pb2.SetMinPositionLimitRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_min_position_limit(request)
        )

    def SetMaxPositionLimit(
        self,
        request: linuxcnc_pb2.SetMaxPositionLimitRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_max_position_limit(request)
        )

    # ---- Jogging ----

    def JogContinuous(
        self,
        request: linuxcnc_pb2.JogContinuousRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.jog_continuous(request)
        )

    def JogIncremental(
        self,
        request: linuxcnc_pb2.JogIncrementalRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.jog_incremental(request)
        )

    def JogStop(
        self,
        request: linuxcnc_pb2.JogStopRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.jog_stop(request)
        )

    # ---- Overrides, feed & velocity ----

    def SetFeedOverride(
        self,
        request: linuxcnc_pb2.SetFeedOverrideRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_feed_override(request)
        )

    def SetFeedOverrideEnable(
        self,
        request: linuxcnc_pb2.SetFeedOverrideEnableRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_feed_override_enable(request)
        )

    def SetRapidOverride(
        self,
        request: linuxcnc_pb2.SetRapidOverrideRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_rapid_override(request)
        )

    def SetMaxVelocity(
        self,
        request: linuxcnc_pb2.SetMaxVelocityRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_max_velocity(request)
        )

    def SetFeedHold(
        self,
        request: linuxcnc_pb2.SetFeedHoldRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_feed_hold(request)
        )

    def SetAdaptiveFeed(
        self,
        request: linuxcnc_pb2.SetAdaptiveFeedRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_adaptive_feed(request)
        )

    # ---- Spindle ----

    def SetSpindle(
        self,
        request: linuxcnc_pb2.SetSpindleRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_spindle(request)
        )

    def SetSpindleOverride(
        self,
        request: linuxcnc_pb2.SetSpindleOverrideRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_spindle_override(request)
        )

    def SetSpindleOverrideEnable(
        self,
        request: linuxcnc_pb2.SetSpindleOverrideEnableRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context,
            lambda: self._command_writer.set_spindle_override_enable(request),
        )

    def SetSpindleBrake(
        self,
        request: linuxcnc_pb2.SetSpindleBrakeRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_spindle_brake(request)
        )

    # ---- Coolant, tooling & I/O ----

    def SetFlood(
        self,
        request: linuxcnc_pb2.SetFloodRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_flood(request)
        )

    def SetMist(
        self,
        request: linuxcnc_pb2.SetMistRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_mist(request)
        )

    def LoadToolTable(
        self,
        request: linuxcnc_pb2.LoadToolTableRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        del request
        return self._command_call(context, self._command_writer.load_tool_table)

    def SetToolOffset(
        self,
        request: linuxcnc_pb2.SetToolOffsetRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_tool_offset(request)
        )

    def SetDigitalOutput(
        self,
        request: linuxcnc_pb2.SetDigitalOutputRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_digital_output(request)
        )

    def SetAnalogOutput(
        self,
        request: linuxcnc_pb2.SetAnalogOutputRequest,
        context: grpc.ServicerContext,
    ) -> linuxcnc_pb2.SendCommandResponse:
        return self._command_call(
            context, lambda: self._command_writer.set_analog_output(request)
        )

    # ---- G-code 2D Preview ----

    def PreviewGCode(
        self,
        request: linuxcnc_pb2.PreviewGCodeRequest,
        context: grpc.ServicerContext,
    ) -> scene_2d_pb2.Scene2D:
        return self._call(
            context,
            lambda: self._gcode_previewer.preview(request),
            scene_2d_pb2.Scene2D,
        )
