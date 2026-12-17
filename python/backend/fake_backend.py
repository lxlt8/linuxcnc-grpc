"""In-memory fake LinuxCNC & HAL backend for hermetic tests and --mock mode."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import threading
from typing import Any

from python.backend.interfaces import (
    CommandTimeoutError,
    FailedPreconditionError,
    HalComponentHandle,
    HalPinHandle,
    LinuxCncConstants,
    NotFoundError,
    StatSnapshot,
)


@dataclass(frozen=True)
class RecordedCommand:
    """Audit log entry recorded by `FakeCommandChannel`."""

    name: str
    args: tuple[Any, ...]
    timeout: float


class FakeStatChannel:
    """In-memory stat channel returning a configurable `StatSnapshot`."""

    def __init__(self, initial: StatSnapshot | None = None) -> None:
        self._lock = threading.Lock()
        self._snapshot = initial or StatSnapshot()
        self.poll_count = 0
        self.poll_error: Exception | None = None

    def set_snapshot(self, snapshot: StatSnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot

    def update(self, **kwargs: Any) -> None:
        with self._lock:
            self._snapshot = replace(self._snapshot, **kwargs)

    def poll_snapshot(self) -> StatSnapshot:
        with self._lock:
            if self.poll_error is not None:
                raise self.poll_error
            self.poll_count += 1
            return self._snapshot


class FakeErrorChannel:
    """In-memory FIFO queue simulating `linuxcnc.error_channel`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queue: deque[tuple[int, str]] = deque()
        self.poll_error: Exception | None = None

    def push(self, kind: int, text: str) -> None:
        with self._lock:
            self._queue.append((kind, text))

    def poll(self) -> tuple[int, str] | None:
        with self._lock:
            if self.poll_error is not None:
                raise self.poll_error
            if not self._queue:
                return None
            return self._queue.popleft()


class FakeIniChannel:
    """In-memory INI lookup store simulating `linuxcnc.ini`."""

    def __init__(self, entries: dict[tuple[str, str], list[str]] | None = None) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], list[str]] = {
            (sec.upper(), key.upper()): list(vals)
            for (sec, key), vals in (entries or {}).items()
        }

    def set(self, section: str, key: str, values: str | list[str]) -> None:
        val_list = [values] if isinstance(values, str) else list(values)
        with self._lock:
            self._entries[(section.upper(), key.upper())] = val_list

    def findall(self, section: str, key: str) -> list[str]:
        with self._lock:
            return list(self._entries.get((section.upper(), key.upper()), []))


class FakeCommandChannel:
    """In-memory command channel that records calls and updates `FakeStatChannel`."""

    def __init__(
        self,
        constants: LinuxCncConstants,
        stat_channel: FakeStatChannel,
    ) -> None:
        self._constants = constants
        self._stat = stat_channel
        self._lock = threading.Lock()
        self.history: list[RecordedCommand] = []
        self.next_result: int | None = None
        self.next_error: Exception | None = None

    def _record(self, name: str, args: tuple[Any, ...], timeout: float) -> int:
        with self._lock:
            self.history.append(RecordedCommand(name=name, args=args, timeout=timeout))
            if self.next_error is not None:
                err = self.next_error
                self.next_error = None
                raise err
            if self.next_result is not None:
                res = self.next_result
                self.next_result = None
                if res == -1:
                    raise CommandTimeoutError(
                        f"Fake command '{name}' timed out after {timeout:.2f}s"
                    )
                return res
            return self._constants.RCS_DONE

    def mode(self, task_mode: int, timeout: float) -> int:
        res = self._record("mode", (task_mode,), timeout)
        self._stat.update(task_mode=task_mode)
        return res

    def state(self, task_state: int, timeout: float) -> int:
        res = self._record("state", (task_state,), timeout)
        estop = 1 if task_state == self._constants.STATE_ESTOP else 0
        enabled = task_state == self._constants.STATE_ON
        self._stat.update(task_state=task_state, estop=estop, enabled=enabled)
        return res

    def abort(self, timeout: float) -> int:
        return self._record("abort", (), timeout)

    def reset_interpreter(self, timeout: float) -> int:
        return self._record("reset_interpreter", (), timeout)

    def program_open(self, file_name: str, timeout: float) -> int:
        res = self._record("program_open", (file_name,), timeout)
        self._stat.update(file=file_name)
        return res

    def mdi(self, command: str, timeout: float) -> int:
        res = self._record("mdi", (command,), timeout)
        self._stat.update(command=command)
        return res

    def auto(self, auto_mode: int, from_line: int | None, timeout: float) -> int:
        return self._record("auto", (auto_mode, from_line), timeout)

    def set_block_delete(self, enabled: bool, timeout: float) -> int:
        res = self._record("set_block_delete", (enabled,), timeout)
        self._stat.update(block_delete=enabled)
        return res

    def set_optional_stop(self, enabled: bool, timeout: float) -> int:
        res = self._record("set_optional_stop", (enabled,), timeout)
        self._stat.update(optional_stop=enabled)
        return res

    def home(self, joint: int, timeout: float) -> int:
        return self._record("home", (joint,), timeout)

    def unhome(self, joint: int, timeout: float) -> int:
        return self._record("unhome", (joint,), timeout)

    def override_limits(self, timeout: float) -> int:
        return self._record("override_limits", (), timeout)

    def teleop_enable(self, enable: int, timeout: float) -> int:
        res = self._record("teleop_enable", (enable,), timeout)
        mode = (
            self._constants.TRAJ_MODE_TELEOP
            if enable
            else self._constants.TRAJ_MODE_FREE
        )
        self._stat.update(motion_mode=mode)
        return res

    def set_min_limit(self, joint: int, limit: float, timeout: float) -> int:
        return self._record("set_min_limit", (joint, limit), timeout)

    def set_max_limit(self, joint: int, limit: float, timeout: float) -> int:
        return self._record("set_max_limit", (joint, limit), timeout)

    def jog_continuous(
        self, joint_mode: bool, joint_or_axis: int, velocity: float, timeout: float
    ) -> int:
        return self._record(
            "jog_continuous", (joint_mode, joint_or_axis, velocity), timeout
        )

    def jog_incremental(
        self,
        joint_mode: bool,
        joint_or_axis: int,
        velocity: float,
        step_size: float,
        timeout: float,
    ) -> int:
        return self._record(
            "jog_incremental",
            (joint_mode, joint_or_axis, velocity, step_size),
            timeout,
        )

    def jog_stop(
        self, joint_mode: bool, joint_or_axis: int, timeout: float
    ) -> int:
        return self._record("jog_stop", (joint_mode, joint_or_axis), timeout)

    def feedrate(self, rate: float, timeout: float) -> int:
        res = self._record("feedrate", (rate,), timeout)
        self._stat.update(feedrate=rate)
        return res

    def set_feed_override(self, enabled: bool, timeout: float) -> int:
        res = self._record("set_feed_override", (enabled,), timeout)
        self._stat.update(feed_override_enabled=enabled)
        return res

    def rapidrate(self, rate: float, timeout: float) -> int:
        res = self._record("rapidrate", (rate,), timeout)
        self._stat.update(rapidrate=rate)
        return res

    def maxvel(self, velocity: float, timeout: float) -> int:
        res = self._record("maxvel", (velocity,), timeout)
        self._stat.update(max_velocity=velocity)
        return res

    def set_feed_hold(self, enabled: bool, timeout: float) -> int:
        res = self._record("set_feed_hold", (enabled,), timeout)
        self._stat.update(feed_hold_enabled=enabled)
        return res

    def set_adaptive_feed(self, enabled: bool, timeout: float) -> int:
        res = self._record("set_adaptive_feed", (enabled,), timeout)
        self._stat.update(adaptive_feed_enabled=enabled)
        return res

    def spindle(
        self, direction: int, speed: float | None, spindle_index: int, timeout: float
    ) -> int:
        return self._record("spindle", (direction, speed, spindle_index), timeout)

    def spindleoverride(
        self, rate: float, spindle_index: int, timeout: float
    ) -> int:
        return self._record("spindleoverride", (rate, spindle_index), timeout)

    def set_spindle_override(
        self, enabled: bool, spindle_index: int, timeout: float
    ) -> int:
        return self._record(
            "set_spindle_override", (enabled, spindle_index), timeout
        )

    def brake(self, engaged: bool, spindle_index: int, timeout: float) -> int:
        return self._record("brake", (engaged, spindle_index), timeout)

    def flood(self, state: int, timeout: float) -> int:
        res = self._record("flood", (state,), timeout)
        self._stat.update(flood=1 if state == self._constants.FLOOD_ON else 0)
        return res

    def mist(self, state: int, timeout: float) -> int:
        res = self._record("mist", (state,), timeout)
        self._stat.update(mist=1 if state == self._constants.MIST_ON else 0)
        return res

    def load_tool_table(self, timeout: float) -> int:
        return self._record("load_tool_table", (), timeout)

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
        return self._record(
            "tool_offset",
            (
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
        return self._record("set_digital_output", (index, value), timeout)

    def set_analog_output(self, index: int, value: float, timeout: float) -> int:
        return self._record("set_analog_output", (index, value), timeout)


class FakeHalPin:
    """In-memory HAL pin handle."""

    def __init__(self, name: str, hal_type: int, hal_dir: int) -> None:
        self._name = name
        self._type = hal_type
        self._dir = hal_dir
        self._value: Any = False if hal_type == 1 else (0.0 if hal_type == 2 else 0)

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
        return self._value

    def set(self, value: Any) -> None:
        self._value = value


class FakeHalComponent:
    """In-memory HAL component simulating ready/unready/exit lifecycle."""

    def __init__(self, name: str, on_exit: Any) -> None:
        self._name = name
        self._on_exit = on_exit
        self.is_ready = False
        self.exited = False
        self.pins: dict[str, FakeHalPin] = {}

    @property
    def name(self) -> str:
        return self._name

    def newpin(self, name: str, hal_type: int, hal_dir: int) -> HalPinHandle:
        if self.exited:
            raise FailedPreconditionError(
                f"HAL component '{self._name}' has already exited"
            )
        if self.is_ready:
            raise FailedPreconditionError(
                f"Cannot create pin '{name}' after HAL component '{self._name}' is ready"
            )
        if name in self.pins:
            raise ValueError(f"Duplicate pin '{name}' on component '{self._name}'")
        pin = FakeHalPin(name=name, hal_type=hal_type, hal_dir=hal_dir)
        self.pins[name] = pin
        return pin

    def ready(self) -> None:
        if self.exited:
            raise FailedPreconditionError(
                f"HAL component '{self._name}' has already exited"
            )
        self.is_ready = True

    def unready(self) -> None:
        if self.exited:
            raise FailedPreconditionError(
                f"HAL component '{self._name}' has already exited"
            )
        self.is_ready = False

    def exit(self) -> None:
        if not self.exited:
            self.exited = True
            self._on_exit(self._name)


class FakeHalBackend:
    """In-memory HAL backend tracking components and system pins."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.components: dict[str, FakeHalComponent] = {}
        self.system_pins: dict[str, Any] = {}

    def _remove(self, name: str) -> None:
        with self._lock:
            self.components.pop(name, None)

    def create_component(self, name: str) -> HalComponentHandle:
        with self._lock:
            if name in self.components:
                raise ValueError(f"HAL component '{name}' already exists")
            comp = FakeHalComponent(name=name, on_exit=self._remove)
            self.components[name] = comp
            return comp

    def component_exists(self, name: str) -> bool:
        with self._lock:
            return name in self.components

    def get_value(self, pin_name: str) -> Any:
        with self._lock:
            if pin_name in self.system_pins:
                return self.system_pins[pin_name]
            raise NotFoundError(f"HAL pin '{pin_name}' not found.")

    def set_p(self, pin_name: str, value: str) -> None:
        with self._lock:
            if pin_name not in self.system_pins:
                raise NotFoundError(f"HAL pin '{pin_name}' not found.")
            existing = self.system_pins[pin_name]
            if isinstance(existing, bool):
                self.system_pins[pin_name] = value.lower() in ("1", "true")
            elif isinstance(existing, int):
                self.system_pins[pin_name] = int(value)
            elif isinstance(existing, float):
                self.system_pins[pin_name] = float(value)
            else:
                self.system_pins[pin_name] = value


class FakeBackend:
    """Aggregate in-memory backend for hermetic tests and --mock execution."""

    def __init__(
        self,
        initial_stat: StatSnapshot | None = None,
        constants: LinuxCncConstants | None = None,
        ini_entries: dict[tuple[str, str], list[str]] | None = None,
    ) -> None:
        self._constants = constants or LinuxCncConstants()
        self._stat = FakeStatChannel(initial=initial_stat)
        self._command = FakeCommandChannel(self._constants, self._stat)
        self._error = FakeErrorChannel()
        self._ini = FakeIniChannel(entries=ini_entries)
        self._hal = FakeHalBackend()

    @property
    def constants(self) -> LinuxCncConstants:
        return self._constants

    @property
    def stat(self) -> FakeStatChannel:
        return self._stat

    @property
    def command(self) -> FakeCommandChannel:
        return self._command

    @property
    def error(self) -> FakeErrorChannel:
        return self._error

    @property
    def ini(self) -> FakeIniChannel:
        return self._ini

    @property
    def hal(self) -> FakeHalBackend:
        return self._hal

    def close(self) -> None:
        for comp in list(self._hal.components.values()):
            comp.exit()
