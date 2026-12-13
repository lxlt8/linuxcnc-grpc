"""Real LinuxCNC & HAL runtime backend using lazy imports and per-channel locks."""

from __future__ import annotations

import importlib
import logging
import os
import sys
import threading
from typing import Any, Callable

from python.backend.interfaces import (
    BackendUnavailableError,
    CommandTimeoutError,
    HalComponentHandle,
    HalPinHandle,
    LinuxCncConstants,
    NotFoundError,
    StatSnapshot,
    ToolEntrySnapshot,
)

logger = logging.getLogger(__name__)


def _prepend_python_path(extra_path: str | None) -> None:
    if not extra_path:
        return
    expanded = os.path.abspath(os.path.expanduser(extra_path))
    if expanded not in sys.path:
        sys.path.insert(0, expanded)


def _import_module(module_name: str, extra_path: str | None = None) -> Any:
    _prepend_python_path(extra_path)
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise BackendUnavailableError(
            f"Failed to import '{module_name}'. Ensure LinuxCNC is installed "
            "(e.g. Debian python3-linuxcnc or sourced scripts/rip-environment) "
            "and that the Python interpreter matches its compiled ABI "
            "(try --config=system_python or --linuxcnc-python-path)."
        ) from exc


def _extract_constants(linuxcnc_mod: Any, hal_mod: Any | None) -> LinuxCncConstants:
    defaults = LinuxCncConstants()

    def _lc(name: str, fallback: int) -> int:
        return int(getattr(linuxcnc_mod, name, fallback))

    def _hal(name: str, fallback: int) -> int:
        if hal_mod is None:
            return fallback
        return int(getattr(hal_mod, name, fallback))

    return LinuxCncConstants(
        LINEAR=_lc("LINEAR", defaults.LINEAR),
        ANGULAR=_lc("ANGULAR", defaults.ANGULAR),
        MODE_MANUAL=_lc("MODE_MANUAL", defaults.MODE_MANUAL),
        MODE_AUTO=_lc("MODE_AUTO", defaults.MODE_AUTO),
        MODE_MDI=_lc("MODE_MDI", defaults.MODE_MDI),
        STATE_ESTOP=_lc("STATE_ESTOP", defaults.STATE_ESTOP),
        STATE_ESTOP_RESET=_lc("STATE_ESTOP_RESET", defaults.STATE_ESTOP_RESET),
        STATE_OFF=_lc("STATE_OFF", defaults.STATE_OFF),
        STATE_ON=_lc("STATE_ON", defaults.STATE_ON),
        EXEC_ERROR=_lc("EXEC_ERROR", defaults.EXEC_ERROR),
        EXEC_DONE=_lc("EXEC_DONE", defaults.EXEC_DONE),
        EXEC_WAITING_FOR_MOTION=_lc(
            "EXEC_WAITING_FOR_MOTION", defaults.EXEC_WAITING_FOR_MOTION
        ),
        EXEC_WAITING_FOR_MOTION_QUEUE=_lc(
            "EXEC_WAITING_FOR_MOTION_QUEUE", defaults.EXEC_WAITING_FOR_MOTION_QUEUE
        ),
        EXEC_WAITING_FOR_IO=_lc("EXEC_WAITING_FOR_IO", defaults.EXEC_WAITING_FOR_IO),
        EXEC_WAITING_FOR_MOTION_AND_IO=_lc(
            "EXEC_WAITING_FOR_MOTION_AND_IO", defaults.EXEC_WAITING_FOR_MOTION_AND_IO
        ),
        EXEC_WAITING_FOR_DELAY=_lc(
            "EXEC_WAITING_FOR_DELAY", defaults.EXEC_WAITING_FOR_DELAY
        ),
        EXEC_WAITING_FOR_SYSTEM_CMD=_lc(
            "EXEC_WAITING_FOR_SYSTEM_CMD", defaults.EXEC_WAITING_FOR_SYSTEM_CMD
        ),
        EXEC_WAITING_FOR_SPINDLE_ORIENTED=_lc(
            "EXEC_WAITING_FOR_SPINDLE_ORIENTED",
            defaults.EXEC_WAITING_FOR_SPINDLE_ORIENTED,
        ),
        INTERP_IDLE=_lc("INTERP_IDLE", defaults.INTERP_IDLE),
        INTERP_READING=_lc("INTERP_READING", defaults.INTERP_READING),
        INTERP_PAUSED=_lc("INTERP_PAUSED", defaults.INTERP_PAUSED),
        INTERP_WAITING=_lc("INTERP_WAITING", defaults.INTERP_WAITING),
        TRAJ_MODE_FREE=_lc("TRAJ_MODE_FREE", defaults.TRAJ_MODE_FREE),
        TRAJ_MODE_COORD=_lc("TRAJ_MODE_COORD", defaults.TRAJ_MODE_COORD),
        TRAJ_MODE_TELEOP=_lc("TRAJ_MODE_TELEOP", defaults.TRAJ_MODE_TELEOP),
        CANON_UNITS_INCHES=defaults.CANON_UNITS_INCHES,
        CANON_UNITS_MM=defaults.CANON_UNITS_MM,
        CANON_UNITS_CM=defaults.CANON_UNITS_CM,
        JOG_STOP=_lc("JOG_STOP", defaults.JOG_STOP),
        JOG_CONTINUOUS=_lc("JOG_CONTINUOUS", defaults.JOG_CONTINUOUS),
        JOG_INCREMENT=_lc("JOG_INCREMENT", defaults.JOG_INCREMENT),
        AUTO_RUN=_lc("AUTO_RUN", defaults.AUTO_RUN),
        AUTO_PAUSE=_lc("AUTO_PAUSE", defaults.AUTO_PAUSE),
        AUTO_RESUME=_lc("AUTO_RESUME", defaults.AUTO_RESUME),
        AUTO_STEP=_lc("AUTO_STEP", defaults.AUTO_STEP),
        AUTO_REVERSE=_lc("AUTO_REVERSE", defaults.AUTO_REVERSE),
        AUTO_FORWARD=_lc("AUTO_FORWARD", defaults.AUTO_FORWARD),
        FLOOD_OFF=_lc("FLOOD_OFF", defaults.FLOOD_OFF),
        FLOOD_ON=_lc("FLOOD_ON", defaults.FLOOD_ON),
        MIST_OFF=_lc("MIST_OFF", defaults.MIST_OFF),
        MIST_ON=_lc("MIST_ON", defaults.MIST_ON),
        BRAKE_RELEASE=_lc("BRAKE_RELEASE", defaults.BRAKE_RELEASE),
        BRAKE_ENGAGE=_lc("BRAKE_ENGAGE", defaults.BRAKE_ENGAGE),
        SPINDLE_OFF=_lc("SPINDLE_OFF", defaults.SPINDLE_OFF),
        SPINDLE_FORWARD=_lc("SPINDLE_FORWARD", defaults.SPINDLE_FORWARD),
        SPINDLE_REVERSE=_lc("SPINDLE_REVERSE", defaults.SPINDLE_REVERSE),
        SPINDLE_INCREASE=_lc("SPINDLE_INCREASE", defaults.SPINDLE_INCREASE),
        SPINDLE_DECREASE=_lc("SPINDLE_DECREASE", defaults.SPINDLE_DECREASE),
        SPINDLE_CONSTANT=_lc("SPINDLE_CONSTANT", defaults.SPINDLE_CONSTANT),
        OPERATOR_ERROR=_lc("OPERATOR_ERROR", defaults.OPERATOR_ERROR),
        OPERATOR_TEXT=_lc("OPERATOR_TEXT", defaults.OPERATOR_TEXT),
        OPERATOR_DISPLAY=_lc("OPERATOR_DISPLAY", defaults.OPERATOR_DISPLAY),
        NML_ERROR=_lc("NML_ERROR", defaults.NML_ERROR),
        NML_TEXT=_lc("NML_TEXT", defaults.NML_TEXT),
        NML_DISPLAY=_lc("NML_DISPLAY", defaults.NML_DISPLAY),
        RCS_DONE=_lc("RCS_DONE", defaults.RCS_DONE),
        RCS_EXEC=_lc("RCS_EXEC", defaults.RCS_EXEC),
        RCS_ERROR=_lc("RCS_ERROR", defaults.RCS_ERROR),
        HAL_BIT=_hal("HAL_BIT", defaults.HAL_BIT),
        HAL_FLOAT=_hal("HAL_FLOAT", defaults.HAL_FLOAT),
        HAL_S32=_hal("HAL_S32", defaults.HAL_S32),
        HAL_U32=_hal("HAL_U32", defaults.HAL_U32),
        HAL_IN=_hal("HAL_IN", defaults.HAL_IN),
        HAL_OUT=_hal("HAL_OUT", defaults.HAL_OUT),
        HAL_IO=_hal("HAL_IO", defaults.HAL_IO),
    )


def _snapshot_tool_table(raw_table: Any) -> tuple[ToolEntrySnapshot, ...]:
    entries: list[ToolEntrySnapshot] = []
    for entry in raw_table:
        tool_id = int(entry.id)
        if tool_id <= 0:
            continue
        entries.append(
            ToolEntrySnapshot(
                id=tool_id,
                offset=(
                    float(entry.xoffset),
                    float(entry.yoffset),
                    float(entry.zoffset),
                    float(entry.aoffset),
                    float(entry.boffset),
                    float(entry.coffset),
                    float(entry.uoffset),
                    float(entry.voffset),
                    float(entry.woffset),
                ),
                diameter=float(entry.diameter),
                front_angle=float(entry.frontangle),
                back_angle=float(entry.backangle),
                orientation=int(entry.orientation),
            )
        )
    return tuple(entries)


class _RealStatChannel:
    def __init__(self, linuxcnc_mod: Any) -> None:
        self._linuxcnc = linuxcnc_mod
        self._lock = threading.Lock()
        self._stat: Any = None

    def _ensure_stat(self) -> Any:
        if self._stat is None:
            try:
                self._stat = self._linuxcnc.stat()
            except Exception as exc:
                raise BackendUnavailableError(
                    f"Failed to open LinuxCNC status channel: {exc}"
                ) from exc
        return self._stat

    def poll_snapshot(self) -> StatSnapshot:
        with self._lock:
            s = self._ensure_stat()
            try:
                s.poll()
            except Exception as exc:
                self._stat = None
                raise BackendUnavailableError(
                    f"Failed to poll LinuxCNC status: {exc}"
                ) from exc

            return StatSnapshot(
                echo_serial_number=int(s.echo_serial_number),
                state=int(s.state),
                # Task
                task_mode=int(s.task_mode),
                task_state=int(s.task_state),
                exec_state=int(s.exec_state),
                interp_state=int(s.interp_state),
                call_level=int(s.call_level),
                motion_line=int(s.motion_line),
                current_line=int(s.current_line),
                read_line=int(s.read_line),
                optional_stop=bool(s.optional_stop),
                block_delete=bool(s.block_delete),
                input_timeout=bool(s.input_timeout),
                file=str(s.file),
                command=str(s.command),
                g5x_offset=tuple(float(v) for v in s.g5x_offset),
                g5x_index=int(s.g5x_index),
                g92_offset=tuple(float(v) for v in s.g92_offset),
                rotation_xy=float(s.rotation_xy),
                tool_offset=tuple(float(v) for v in s.tool_offset),
                gcodes=tuple(int(v) for v in s.gcodes),
                mcodes=tuple(int(v) for v in s.mcodes),
                settings=tuple(float(v) for v in s.settings),
                program_units=int(s.program_units),
                interpreter_errcode=int(s.interpreter_errcode),
                task_paused=int(s.task_paused),
                delay_left=float(s.delay_left),
                queued_mdi_commands=int(s.queued_mdi_commands),
                ini_filename=str(getattr(s, "ini_filename", "")),
                # IO
                pocket_prepped=int(s.pocket_prepped),
                tool_in_spindle=int(s.tool_in_spindle),
                tool_from_pocket=int(getattr(s, "tool_from_pocket", 0)),
                tool_table=_snapshot_tool_table(getattr(s, "tool_table", ())),
                mist=int(s.mist),
                flood=int(s.flood),
                estop=int(s.estop),
                lube=int(s.lube),
                lube_level=int(s.lube_level),
                # Trajectory
                linear_units=float(s.linear_units),
                angular_units=float(s.angular_units),
                cycle_time=float(s.cycle_time),
                joints=int(s.joints),
                spindles=int(s.spindles),
                axis_mask=int(s.axis_mask),
                motion_mode=int(s.motion_mode),
                enabled=bool(s.enabled),
                inpos=bool(s.inpos),
                queue=int(s.queue),
                active_queue=int(s.active_queue),
                queue_full=bool(s.queue_full),
                motion_id=int(s.motion_id),
                paused=bool(s.paused),
                feedrate=float(s.feedrate),
                rapidrate=float(s.rapidrate),
                position=tuple(float(v) for v in s.position),
                actual_position=tuple(float(v) for v in s.actual_position),
                velocity=float(s.velocity),
                acceleration=float(s.acceleration),
                max_velocity=float(s.max_velocity),
                max_acceleration=float(s.max_acceleration),
                probed_position=tuple(float(v) for v in s.probed_position),
                probe_tripped=bool(s.probe_tripped),
                probing=bool(s.probing),
                probe_val=int(s.probe_val),
                kinematics_type=int(s.kinematics_type),
                motion_type=int(s.motion_type),
                distance_to_go=float(s.distance_to_go),
                dtg=tuple(float(v) for v in s.dtg),
                current_vel=float(s.current_vel),
                feed_override_enabled=bool(s.feed_override_enabled),
                adaptive_feed_enabled=bool(s.adaptive_feed_enabled),
                feed_hold_enabled=bool(s.feed_hold_enabled),
                # Motion arrays & misc
                joint=tuple(dict(j) for j in s.joint),
                axis=tuple(dict(a) for a in s.axis),
                spindle=tuple(dict(sp) for sp in s.spindle),
                din=tuple(int(v) for v in s.din),
                dout=tuple(int(v) for v in s.dout),
                ain=tuple(float(v) for v in s.ain),
                aout=tuple(float(v) for v in s.aout),
                misc_error=tuple(int(v) for v in getattr(s, "misc_error", ())),
                debug=int(s.debug),
                num_extrajoints=int(getattr(s, "num_extrajoints", 0)),
            )


class _RealErrorChannel:
    def __init__(self, linuxcnc_mod: Any) -> None:
        self._linuxcnc = linuxcnc_mod
        self._lock = threading.Lock()
        self._channel: Any = None

    def _ensure_channel(self) -> Any:
        if self._channel is None:
            try:
                self._channel = self._linuxcnc.error_channel()
            except Exception as exc:
                raise BackendUnavailableError(
                    f"Failed to open LinuxCNC error channel: {exc}"
                ) from exc
        return self._channel

    def poll(self) -> tuple[int, str] | None:
        with self._lock:
            ch = self._ensure_channel()
            try:
                result = ch.poll()
            except Exception as exc:
                self._channel = None
                raise BackendUnavailableError(
                    f"Failed to poll LinuxCNC error channel: {exc}"
                ) from exc
            if result is None:
                return None
            kind, text = result
            return (int(kind), str(text))


class _RealIniChannel:
    def __init__(
        self,
        linuxcnc_mod: Any,
        stat_channel: _RealStatChannel,
        explicit_ini_file: str | None = None,
    ) -> None:
        self._linuxcnc = linuxcnc_mod
        self._stat = stat_channel
        self._explicit_ini_file = explicit_ini_file or os.environ.get("INI_FILE_NAME")
        self._lock = threading.Lock()
        self._cached_path: str | None = None
        self._ini_obj: Any = None

    def _resolve_ini(self) -> Any:
        path = self._explicit_ini_file
        if not path:
            snap = self._stat.poll_snapshot()
            path = snap.ini_filename
        if not path:
            raise BackendUnavailableError(
                "No LinuxCNC INI filename available (pass --ini-file or ensure LinuxCNC is running)."
            )
        if self._ini_obj is None or self._cached_path != path:
            try:
                self._ini_obj = self._linuxcnc.ini(path)
                self._cached_path = path
            except Exception as exc:
                raise BackendUnavailableError(
                    f"Failed to open LinuxCNC INI file '{path}': {exc}"
                ) from exc
        return self._ini_obj

    def findall(self, section: str, key: str) -> list[str]:
        with self._lock:
            ini = self._resolve_ini()
            return [str(v) for v in ini.findall(section, key)]


class _RealCommandChannel:
    def __init__(self, linuxcnc_mod: Any, constants: LinuxCncConstants) -> None:
        self._linuxcnc = linuxcnc_mod
        self._constants = constants
        self._lock = threading.Lock()
        self._cmd: Any = None

    def _ensure_cmd(self) -> Any:
        if self._cmd is None:
            try:
                self._cmd = self._linuxcnc.command()
            except Exception as exc:
                raise BackendUnavailableError(
                    f"Failed to open LinuxCNC command channel: {exc}"
                ) from exc
        return self._cmd

    def _run(self, fn: Callable[[Any], None], timeout: float) -> int:
        with self._lock:
            cmd = self._ensure_cmd()
            try:
                fn(cmd)
                wait_result = int(cmd.wait_complete(timeout))
            except (ValueError, TypeError):
                raise
            except Exception as exc:
                self._cmd = None
                raise BackendUnavailableError(
                    f"LinuxCNC command channel error: {exc}"
                ) from exc

            if wait_result == -1:
                raise CommandTimeoutError(
                    f"LinuxCNC command timed out after {timeout:.2f}s"
                )
            return wait_result

    def mode(self, task_mode: int, timeout: float) -> int:
        return self._run(lambda c: c.mode(task_mode), timeout)

    def state(self, task_state: int, timeout: float) -> int:
        return self._run(lambda c: c.state(task_state), timeout)

    def abort(self, timeout: float) -> int:
        return self._run(lambda c: c.abort(), timeout)

    def reset_interpreter(self, timeout: float) -> int:
        return self._run(lambda c: c.reset_interpreter(), timeout)

    def program_open(self, file_name: str, timeout: float) -> int:
        return self._run(lambda c: c.program_open(file_name), timeout)

    def mdi(self, command: str, timeout: float) -> int:
        return self._run(lambda c: c.mdi(command), timeout)

    def auto(self, auto_mode: int, from_line: int | None, timeout: float) -> int:
        if auto_mode == self._constants.AUTO_RUN:
            line = 0 if from_line is None else from_line
            return self._run(lambda c: c.auto(auto_mode, line), timeout)
        return self._run(lambda c: c.auto(auto_mode), timeout)

    def set_block_delete(self, enabled: bool, timeout: float) -> int:
        return self._run(lambda c: c.set_block_delete(enabled), timeout)

    def set_optional_stop(self, enabled: bool, timeout: float) -> int:
        return self._run(lambda c: c.set_optional_stop(enabled), timeout)

    def home(self, joint: int, timeout: float) -> int:
        return self._run(lambda c: c.home(joint), timeout)

    def unhome(self, joint: int, timeout: float) -> int:
        return self._run(lambda c: c.unhome(joint), timeout)

    def override_limits(self, timeout: float) -> int:
        return self._run(lambda c: c.override_limits(), timeout)

    def teleop_enable(self, enable: int, timeout: float) -> int:
        return self._run(lambda c: c.teleop_enable(enable), timeout)

    def set_min_limit(self, joint: int, limit: float, timeout: float) -> int:
        return self._run(lambda c: c.set_min_limit(joint, limit), timeout)

    def set_max_limit(self, joint: int, limit: float, timeout: float) -> int:
        return self._run(lambda c: c.set_max_limit(joint, limit), timeout)

    def jog_continuous(
        self, joint_mode: bool, joint_or_axis: int, velocity: float, timeout: float
    ) -> int:
        return self._run(
            lambda c: c.jog(
                self._constants.JOG_CONTINUOUS,
                bool(joint_mode),
                joint_or_axis,
                velocity,
            ),
            timeout,
        )

    def jog_incremental(
        self,
        joint_mode: bool,
        joint_or_axis: int,
        velocity: float,
        step_size: float,
        timeout: float,
    ) -> int:
        return self._run(
            lambda c: c.jog(
                self._constants.JOG_INCREMENT,
                bool(joint_mode),
                joint_or_axis,
                velocity,
                step_size,
            ),
            timeout,
        )

    def jog_stop(
        self, joint_mode: bool, joint_or_axis: int, timeout: float
    ) -> int:
        return self._run(
            lambda c: c.jog(
                self._constants.JOG_STOP,
                bool(joint_mode),
                joint_or_axis,
            ),
            timeout,
        )

    def feedrate(self, rate: float, timeout: float) -> int:
        return self._run(lambda c: c.feedrate(rate), timeout)

    def set_feed_override(self, enabled: bool, timeout: float) -> int:
        return self._run(lambda c: c.set_feed_override(1 if enabled else 0), timeout)

    def rapidrate(self, rate: float, timeout: float) -> int:
        return self._run(lambda c: c.rapidrate(rate), timeout)

    def maxvel(self, velocity: float, timeout: float) -> int:
        return self._run(lambda c: c.maxvel(velocity), timeout)

    def set_feed_hold(self, enabled: bool, timeout: float) -> int:
        return self._run(lambda c: c.set_feed_hold(1 if enabled else 0), timeout)

    def set_adaptive_feed(self, enabled: bool, timeout: float) -> int:
        return self._run(lambda c: c.set_adaptive_feed(1 if enabled else 0), timeout)

    def spindle(
        self, direction: int, speed: float | None, spindle_index: int, timeout: float
    ) -> int:
        if direction in (
            self._constants.SPINDLE_FORWARD,
            self._constants.SPINDLE_REVERSE,
        ):
            spd = 0.0 if speed is None else float(speed)
            return self._run(
                lambda c: c.spindle(direction, spd, spindle_index), timeout
            )
        return self._run(lambda c: c.spindle(direction, spindle_index), timeout)

    def spindleoverride(
        self, rate: float, spindle_index: int, timeout: float
    ) -> int:
        return self._run(
            lambda c: c.spindleoverride(rate, spindle_index), timeout
        )

    def set_spindle_override(
        self, enabled: bool, spindle_index: int, timeout: float
    ) -> int:
        return self._run(
            lambda c: c.set_spindle_override(1 if enabled else 0, spindle_index),
            timeout,
        )

    def brake(self, engaged: bool, spindle_index: int, timeout: float) -> int:
        flag = (
            self._constants.BRAKE_ENGAGE
            if engaged
            else self._constants.BRAKE_RELEASE
        )
        return self._run(lambda c: c.brake(flag, spindle_index), timeout)

    def flood(self, state: int, timeout: float) -> int:
        return self._run(lambda c: c.flood(state), timeout)

    def mist(self, state: int, timeout: float) -> int:
        return self._run(lambda c: c.mist(state), timeout)

    def load_tool_table(self, timeout: float) -> int:
        return self._run(lambda c: c.load_tool_table(), timeout)

    def tool_offset(
        self,
        tool_no: int,
        z_offset: float,
        x_offset: float,
        diameter: float,
        front_angle: float,
        back_angle: float,
        orientation: int,
        timeout: float,
    ) -> int:
        return self._run(
            lambda c: c.tool_offset(
                tool_no,
                z_offset,
                x_offset,
                diameter,
                front_angle,
                back_angle,
                orientation,
            ),
            timeout,
        )

    def set_digital_output(self, index: int, value: bool, timeout: float) -> int:
        return self._run(
            lambda c: c.set_digital_output(index, 1 if value else 0), timeout
        )

    def set_analog_output(self, index: int, value: float, timeout: float) -> int:
        return self._run(lambda c: c.set_analog_output(index, value), timeout)


class _RealHalPin:
    def __init__(self, pin_obj: Any, short_name: str, hal_type: int, hal_dir: int) -> None:
        self._pin = pin_obj
        self._name = short_name
        self._type = hal_type
        self._dir = hal_dir

    @property
    def name(self) -> str:
        return self._name

    @property
    def type(self) -> int:
        return self._type

    @property
    def dir(self) -> int:
        return self._dir

    def get(self) -> Any:
        return self._pin.get()

    def set(self, value: Any) -> None:
        self._pin.set(value)


class _RealHalComponent:
    def __init__(self, comp_obj: Any, name: str) -> None:
        self._comp = comp_obj
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    def newpin(self, name: str, hal_type: int, hal_dir: int) -> HalPinHandle:
        pin = self._comp.newpin(name, hal_type, hal_dir)
        return _RealHalPin(pin, name, hal_type, hal_dir)

    def ready(self) -> None:
        self._comp.ready()

    def unready(self) -> None:
        self._comp.unready()

    def exit(self) -> None:
        self._comp.exit()


class _RealHalBackend:
    def __init__(self, hal_mod: Any) -> None:
        self._hal = hal_mod
        self._lock = threading.Lock()
        self._anchor_comp: Any = None

    def _ensure_hal_attached(self) -> None:
        """Ensure HAL shared memory is initialized for module-level hal.* calls.

        LinuxCNC's `halmodule.cc` requires `hal_shmem_base` to be initialized
        by creating at least one `hal.component(...)` in the process before
        calling `component_exists`, `get_value`, or `set_p`.
        """
        with self._lock:
            if self._anchor_comp is not None:
                return
            anchor_name = f"linuxcnc_grpc_{os.getpid()}"
            try:
                comp = self._hal.component(anchor_name)
                comp.ready()
                self._anchor_comp = comp
            except Exception as exc:
                raise BackendUnavailableError(
                    f"Failed to attach to LinuxCNC HAL ({anchor_name}): {exc}"
                ) from exc

    def create_component(self, name: str) -> HalComponentHandle:
        self._ensure_hal_attached()
        try:
            comp = self._hal.component(name)
        except Exception as exc:
            raise BackendUnavailableError(
                f"Failed to create HAL component '{name}': {exc}"
            ) from exc
        return _RealHalComponent(comp, name)

    def component_exists(self, name: str) -> bool:
        self._ensure_hal_attached()
        try:
            return bool(self._hal.component_exists(name))
        except Exception as exc:
            raise BackendUnavailableError(
                f"Failed to check HAL component '{name}': {exc}"
            ) from exc

    def get_value(self, pin_name: str) -> Any:
        self._ensure_hal_attached()
        try:
            return self._hal.get_value(pin_name)
        except NameError as exc:
            raise NotFoundError(f"HAL pin/signal/param '{pin_name}' not found.") from exc
        except Exception as exc:
            raise BackendUnavailableError(
                f"Failed to read HAL pin '{pin_name}': {exc}"
            ) from exc

    def set_p(self, pin_name: str, value: str) -> None:
        self._ensure_hal_attached()
        try:
            self._hal.set_p(pin_name, value)
        except Exception as exc:
            raise BackendUnavailableError(
                f"Failed to set HAL pin '{pin_name}': {exc}"
            ) from exc

    def close(self) -> None:
        with self._lock:
            comp = self._anchor_comp
            self._anchor_comp = None
        if comp is not None:
            try:
                comp.exit()
            except Exception:
                logger.exception("Error exiting internal HAL anchor component")


class LinuxCncBackend:
    """Real LinuxCNC backend lazily importing `linuxcnc` and `hal`."""

    def __init__(
        self,
        linuxcnc_python_path: str | None = None,
        ini_file: str | None = None,
    ) -> None:
        extra_path = linuxcnc_python_path or os.environ.get("LINUXCNC_PYTHON_PATH")
        self._linuxcnc_mod = _import_module("linuxcnc", extra_path)
        self._hal_mod: Any | None = None
        try:
            self._hal_mod = _import_module("hal", extra_path)
        except BackendUnavailableError:
            logger.warning(
                "Could not import 'hal' module; HAL RPCs will fail until available."
            )

        self._constants = _extract_constants(self._linuxcnc_mod, self._hal_mod)
        self._stat = _RealStatChannel(self._linuxcnc_mod)
        self._command = _RealCommandChannel(self._linuxcnc_mod, self._constants)
        self._error = _RealErrorChannel(self._linuxcnc_mod)
        self._ini = _RealIniChannel(
            self._linuxcnc_mod, self._stat, explicit_ini_file=ini_file
        )
        self._hal: _RealHalBackend | None = (
            _RealHalBackend(self._hal_mod) if self._hal_mod is not None else None
        )

    @property
    def constants(self) -> LinuxCncConstants:
        return self._constants

    @property
    def stat(self) -> _RealStatChannel:
        return self._stat

    @property
    def command(self) -> _RealCommandChannel:
        return self._command

    @property
    def error(self) -> _RealErrorChannel:
        return self._error

    @property
    def ini(self) -> _RealIniChannel:
        return self._ini

    @property
    def hal(self) -> _RealHalBackend:
        if self._hal is None:
            raise BackendUnavailableError("LinuxCNC 'hal' module is not available.")
        return self._hal

    def close(self) -> None:
        """Release the internal HAL anchor component on server shutdown."""
        if self._hal is not None:
            self._hal.close()
