"""Abstract backend interfaces, snapshots, constants, and domain errors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class BackendError(RuntimeError):
    """Base error for LinuxCNC/HAL backend failures."""


class BackendUnavailableError(BackendError):
    """Raised when LinuxCNC/HAL modules or runtime channels are unavailable."""


class CommandTimeoutError(BackendError):
    """Raised when waiting for a LinuxCNC command to complete times out."""


class InvalidArgumentError(ValueError):
    """Raised when a request contains an invalid enum, type, or parameter."""


class AlreadyExistsError(BackendError):
    """Raised when creating a HAL component or pin that already exists."""


class NotFoundError(BackendError):
    """Raised when a requested HAL component, pin, or error entry is not found."""


class FailedPreconditionError(BackendError):
    """Raised when an operation cannot be executed in the current state."""


@dataclass(frozen=True)
class LinuxCncConstants:
    """Integer constants exposed by the `linuxcnc` and `hal` Python modules.

    Defaults match LinuxCNC 2.9 (`emcmodule.cc`, `halmodule.cc`, `canon.hh`).
    `LinuxCncBackend` populates these directly from the loaded modules at runtime.
    """

    # Joint types (EMC_LINEAR / EMC_ANGULAR -> linuxcnc.LINEAR / ANGULAR)
    LINEAR: int = 1
    ANGULAR: int = 2

    # Task modes (EMC_TASK_MODE_ENUM)
    MODE_MANUAL: int = 1
    MODE_AUTO: int = 2
    MODE_MDI: int = 3

    # Task states (EMC_TASK_STATE_ENUM)
    STATE_ESTOP: int = 1
    STATE_ESTOP_RESET: int = 2
    STATE_OFF: int = 3
    STATE_ON: int = 4

    # Task exec states (EMC_TASK_EXEC_ENUM)
    EXEC_ERROR: int = 1
    EXEC_DONE: int = 2
    EXEC_WAITING_FOR_MOTION: int = 3
    EXEC_WAITING_FOR_MOTION_QUEUE: int = 4
    EXEC_WAITING_FOR_IO: int = 5
    EXEC_WAITING_FOR_MOTION_AND_IO: int = 6
    EXEC_WAITING_FOR_DELAY: int = 7
    EXEC_WAITING_FOR_SYSTEM_CMD: int = 8
    EXEC_WAITING_FOR_SPINDLE_ORIENTED: int = 9

    # Interpreter states (EMC_TASK_INTERP_ENUM)
    INTERP_IDLE: int = 1
    INTERP_READING: int = 2
    INTERP_PAUSED: int = 3
    INTERP_WAITING: int = 4

    # Trajectory modes (EMC_TRAJ_MODE_ENUM)
    TRAJ_MODE_FREE: int = 1
    TRAJ_MODE_COORD: int = 2
    TRAJ_MODE_TELEOP: int = 3

    # Canonical length units (canon.hh CANON_UNITS)
    CANON_UNITS_INCHES: int = 1
    CANON_UNITS_MM: int = 2
    CANON_UNITS_CM: int = 3

    # Jog command types
    JOG_STOP: int = 0
    JOG_CONTINUOUS: int = 1
    JOG_INCREMENT: int = 2

    # Auto modes
    AUTO_RUN: int = 0
    AUTO_PAUSE: int = 1
    AUTO_RESUME: int = 2
    AUTO_STEP: int = 3
    AUTO_REVERSE: int = 4
    AUTO_FORWARD: int = 5

    # Coolant
    FLOOD_OFF: int = 0
    FLOOD_ON: int = 1
    MIST_OFF: int = 0
    MIST_ON: int = 1

    # Spindle brake
    BRAKE_RELEASE: int = 0
    BRAKE_ENGAGE: int = 1

    # Spindle commands
    SPINDLE_OFF: int = 0
    SPINDLE_FORWARD: int = 1
    SPINDLE_REVERSE: int = -1
    SPINDLE_INCREASE: int = 10
    SPINDLE_DECREASE: int = 11
    SPINDLE_CONSTANT: int = 12

    # Error channel types (nml_oi.hh / emc_nml.hh)
    OPERATOR_ERROR: int = 11
    OPERATOR_TEXT: int = 12
    OPERATOR_DISPLAY: int = 13
    NML_ERROR: int = 1
    NML_TEXT: int = 2
    NML_DISPLAY: int = 3

    # RCS wait_complete / stat.state return values
    RCS_DONE: int = 1
    RCS_EXEC: int = 2
    RCS_ERROR: int = 3

    # HAL types & directions
    HAL_BIT: int = 1
    HAL_FLOAT: int = 2
    HAL_S32: int = 3
    HAL_U32: int = 4
    HAL_IN: int = 16
    HAL_OUT: int = 32
    HAL_IO: int = 48


def _zero_pose() -> tuple[float, ...]:
    return (0.0,) * 9


@dataclass(frozen=True)
class ToolEntrySnapshot:
    """Immutable snapshot of a single `linuxcnc.stat.tool_table` entry."""

    id: int = 0
    offset: tuple[float, ...] = field(default_factory=_zero_pose)
    diameter: float = 0.0
    front_angle: float = 0.0
    back_angle: float = 0.0
    orientation: int = 0


@dataclass(frozen=True)
class StatSnapshot:
    """Thread-safe point-in-time snapshot of `linuxcnc.stat` fields."""

    # General NML status
    echo_serial_number: int = 0
    state: int = 1  # RCS_DONE

    # Task
    task_mode: int = 1  # MODE_MANUAL
    task_state: int = 1  # STATE_ESTOP
    exec_state: int = 2  # EXEC_DONE
    interp_state: int = 1  # INTERP_IDLE
    call_level: int = 0
    motion_line: int = 0
    current_line: int = 0
    read_line: int = 0
    optional_stop: bool = False
    block_delete: bool = False
    input_timeout: bool = False
    file: str = ""
    command: str = ""
    g5x_offset: tuple[float, ...] = field(default_factory=_zero_pose)
    g5x_index: int = 1
    g92_offset: tuple[float, ...] = field(default_factory=_zero_pose)
    rotation_xy: float = 0.0
    tool_offset: tuple[float, ...] = field(default_factory=_zero_pose)
    gcodes: tuple[int, ...] = ()
    mcodes: tuple[int, ...] = ()
    settings: tuple[float, ...] = ()
    program_units: int = 2  # CANON_UNITS_MM
    interpreter_errcode: int = 0
    task_paused: int = 0
    delay_left: float = 0.0
    queued_mdi_commands: int = 0
    ini_filename: str = ""

    # IO
    pocket_prepped: int = -1
    tool_in_spindle: int = 0
    tool_from_pocket: int = 0
    tool_table: tuple[ToolEntrySnapshot, ...] = ()
    mist: int = 0
    flood: int = 0
    estop: int = 1
    lube: int = 0
    lube_level: int = 0

    # Trajectory
    linear_units: float = 1.0
    angular_units: float = 1.0
    cycle_time: float = 0.0
    joints: int = 0
    spindles: int = 0
    axis_mask: int = 0
    motion_mode: int = 1  # TRAJ_MODE_FREE
    enabled: bool = False
    inpos: bool = True
    queue: int = 0
    active_queue: int = 0
    queue_full: bool = False
    motion_id: int = 0
    paused: bool = False
    feedrate: float = 1.0
    rapidrate: float = 1.0
    position: tuple[float, ...] = field(default_factory=_zero_pose)
    actual_position: tuple[float, ...] = field(default_factory=_zero_pose)
    velocity: float = 0.0
    acceleration: float = 0.0
    max_velocity: float = 0.0
    max_acceleration: float = 0.0
    probed_position: tuple[float, ...] = field(default_factory=_zero_pose)
    probe_tripped: bool = False
    probing: bool = False
    probe_val: int = 0
    kinematics_type: int = 1
    motion_type: int = 0
    distance_to_go: float = 0.0
    dtg: tuple[float, ...] = field(default_factory=_zero_pose)
    current_vel: float = 0.0
    feed_override_enabled: bool = True
    adaptive_feed_enabled: bool = False
    feed_hold_enabled: bool = False

    # Motion arrays & misc
    joint: tuple[dict[str, Any], ...] = ()
    axis: tuple[dict[str, Any], ...] = ()
    spindle: tuple[dict[str, Any], ...] = ()
    din: tuple[int, ...] = ()
    dout: tuple[int, ...] = ()
    ain: tuple[float, ...] = ()
    aout: tuple[float, ...] = ()
    misc_error: tuple[int, ...] = ()
    debug: int = 0
    num_extrajoints: int = 0


class StatChannel(Protocol):
    """Thread-safe status reader channel."""

    def poll_snapshot(self) -> StatSnapshot:
        """Poll LinuxCNC status and return an immutable snapshot."""
        ...


class ErrorChannel(Protocol):
    """Thread-safe error queue reader channel."""

    def poll(self) -> tuple[int, str] | None:
        """Pop the next (kind, text) error tuple, or None if queue is empty."""
        ...


class IniChannel(Protocol):
    """Thread-safe INI file lookup channel (`linuxcnc.ini`)."""

    def findall(self, section: str, key: str) -> list[str]:
        """Return all values matching `[section] key` (empty list if missing)."""
        ...


class CommandChannel(Protocol):
    """Thread-safe command sender executing command + wait_complete atomically."""

    def mode(self, task_mode: int, timeout: float) -> int: ...
    def state(self, task_state: int, timeout: float) -> int: ...
    def abort(self, timeout: float) -> int: ...
    def reset_interpreter(self, timeout: float) -> int: ...
    def program_open(self, file_name: str, timeout: float) -> int: ...
    def mdi(self, command: str, timeout: float) -> int: ...
    def auto(self, auto_mode: int, from_line: int | None, timeout: float) -> int: ...
    def set_block_delete(self, enabled: bool, timeout: float) -> int: ...
    def set_optional_stop(self, enabled: bool, timeout: float) -> int: ...
    def home(self, joint: int, timeout: float) -> int: ...
    def unhome(self, joint: int, timeout: float) -> int: ...
    def override_limits(self, timeout: float) -> int: ...
    def teleop_enable(self, enable: int, timeout: float) -> int: ...
    def set_min_limit(self, joint: int, limit: float, timeout: float) -> int: ...
    def set_max_limit(self, joint: int, limit: float, timeout: float) -> int: ...
    def jog_continuous(
        self, joint_mode: bool, joint_or_axis: int, velocity: float, timeout: float
    ) -> int: ...
    def jog_incremental(
        self,
        joint_mode: bool,
        joint_or_axis: int,
        velocity: float,
        step_size: float,
        timeout: float,
    ) -> int: ...
    def jog_stop(
        self, joint_mode: bool, joint_or_axis: int, timeout: float
    ) -> int: ...
    def feedrate(self, rate: float, timeout: float) -> int: ...
    def set_feed_override(self, enabled: bool, timeout: float) -> int: ...
    def rapidrate(self, rate: float, timeout: float) -> int: ...
    def maxvel(self, velocity: float, timeout: float) -> int: ...
    def set_feed_hold(self, enabled: bool, timeout: float) -> int: ...
    def set_adaptive_feed(self, enabled: bool, timeout: float) -> int: ...
    def spindle(
        self, direction: int, speed: float | None, spindle_index: int, timeout: float
    ) -> int: ...
    def spindleoverride(
        self, rate: float, spindle_index: int, timeout: float
    ) -> int: ...
    def set_spindle_override(
        self, enabled: bool, spindle_index: int, timeout: float
    ) -> int: ...
    def brake(self, engaged: bool, spindle_index: int, timeout: float) -> int: ...
    def flood(self, state: int, timeout: float) -> int: ...
    def mist(self, state: int, timeout: float) -> int: ...
    def load_tool_table(self, timeout: float) -> int: ...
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
    ) -> int: ...
    def set_digital_output(self, index: int, value: bool, timeout: float) -> int: ...
    def set_analog_output(self, index: int, value: float, timeout: float) -> int: ...


class HalPinHandle(Protocol):
    """Handle to a single HAL pin."""

    @property
    def name(self) -> str: ...

    @property
    def type(self) -> int: ...

    @property
    def dir(self) -> int: ...

    def get(self) -> Any: ...
    def set(self, value: Any) -> None: ...


class HalComponentHandle(Protocol):
    """Handle to a managed userspace HAL component."""

    @property
    def name(self) -> str: ...

    def newpin(self, name: str, hal_type: int, hal_dir: int) -> HalPinHandle: ...
    def ready(self) -> None: ...
    def unready(self) -> None: ...
    def exit(self) -> None: ...


class HalBackend(Protocol):
    """Factory and direct HAL pin/parameter operations."""

    def create_component(self, name: str) -> HalComponentHandle: ...
    def component_exists(self, name: str) -> bool: ...
    def get_value(self, pin_name: str) -> Any: ...
    def set_p(self, pin_name: str, value: str) -> None: ...


class LinuxCncBackendProtocol(Protocol):
    """Aggregate backend bundling constants and all channels."""

    @property
    def constants(self) -> LinuxCncConstants: ...

    @property
    def stat(self) -> StatChannel: ...

    @property
    def command(self) -> CommandChannel: ...

    @property
    def error(self) -> ErrorChannel: ...

    @property
    def ini(self) -> IniChannel: ...

    @property
    def hal(self) -> HalBackend: ...

    def close(self) -> None: ...
