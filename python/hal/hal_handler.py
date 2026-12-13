"""Manages LinuxCNC userspace HAL components and pins for gRPC RPCs."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import threading
from typing import Any

from proto.linuxcnc import linuxcnc_pb2
from proto.linuxcnc.hal import component_pb2, pin_pb2
from python.backend.interfaces import (
    AlreadyExistsError,
    FailedPreconditionError,
    HalBackend,
    HalComponentHandle,
    HalPinHandle,
    InvalidArgumentError,
    LinuxCncConstants,
    NotFoundError,
)

logger = logging.getLogger(__name__)


def _python_value_to_proto(
    value: Any, proto_type: int | None = None
) -> pin_pb2.HalPinValue:
    if proto_type == pin_pb2.HAL_PIN_TYPE_BIT or isinstance(value, bool):
        return pin_pb2.HalPinValue(bit_value=bool(value))
    if proto_type == pin_pb2.HAL_PIN_TYPE_FLOAT or isinstance(value, float):
        return pin_pb2.HalPinValue(float_value=float(value))
    if proto_type == pin_pb2.HAL_PIN_TYPE_U32:
        return pin_pb2.HalPinValue(u32_value=int(value))
    if proto_type == pin_pb2.HAL_PIN_TYPE_S32 or isinstance(value, int):
        return pin_pb2.HalPinValue(s32_value=int(value))
    raise InvalidArgumentError(
        f"Unsupported HAL pin value type: {type(value).__name__}"
    )


def _proto_value_to_python(
    pin_value: pin_pb2.HalPinValue, expected_type: int | None = None
) -> Any:
    branch = pin_value.WhichOneof("value")
    if branch is None:
        raise InvalidArgumentError("HalPinValue must set one of its value fields.")

    if expected_type is not None:
        expected_branch = {
            pin_pb2.HAL_PIN_TYPE_BIT: "bit_value",
            pin_pb2.HAL_PIN_TYPE_FLOAT: "float_value",
            pin_pb2.HAL_PIN_TYPE_S32: "s32_value",
            pin_pb2.HAL_PIN_TYPE_U32: "u32_value",
        }.get(expected_type)
        if expected_branch is not None and branch != expected_branch:
            raise InvalidArgumentError(
                f"HalPinValue branch '{branch}' does not match pin type "
                f"(expected '{expected_branch}')."
            )

    if branch == "bit_value":
        return bool(pin_value.bit_value)
    if branch == "float_value":
        return float(pin_value.float_value)
    if branch == "s32_value":
        return int(pin_value.s32_value)
    if branch == "u32_value":
        return int(pin_value.u32_value)
    raise InvalidArgumentError(f"Unsupported HalPinValue branch: {branch}")


@dataclass
class _ManagedPin:
    name: str
    component_name: str
    proto_type: int
    proto_dir: int
    handle: HalPinHandle

    def to_proto(self) -> pin_pb2.HalPin:
        return pin_pb2.HalPin(
            name=self.name,
            component_name=self.component_name,
            type=self.proto_type,
            dir=self.proto_dir,
            value=_python_value_to_proto(self.handle.get(), self.proto_type),
        )


@dataclass
class _ManagedComponent:
    name: str
    handle: HalComponentHandle
    ready: bool = False
    pins: dict[str, _ManagedPin] = field(default_factory=dict)

    def to_proto(self) -> component_pb2.HalComponent:
        return component_pb2.HalComponent(
            name=self.name,
            ready=self.ready,
        )


class HalHandler:
    """Thread-safe registry for userspace HAL components and managed/system pins."""

    def __init__(
        self,
        hal_backend: HalBackend,
        constants: LinuxCncConstants,
    ) -> None:
        self._hal = hal_backend
        self._constants = constants
        self._lock = threading.Lock()
        self._components: dict[str, _ManagedComponent] = {}

        self._pin_type_map: dict[int, int] = {
            pin_pb2.HAL_PIN_TYPE_BIT: constants.HAL_BIT,
            pin_pb2.HAL_PIN_TYPE_FLOAT: constants.HAL_FLOAT,
            pin_pb2.HAL_PIN_TYPE_S32: constants.HAL_S32,
            pin_pb2.HAL_PIN_TYPE_U32: constants.HAL_U32,
        }
        self._pin_dir_map: dict[int, int] = {
            pin_pb2.HAL_PIN_DIR_IN: constants.HAL_IN,
            pin_pb2.HAL_PIN_DIR_OUT: constants.HAL_OUT,
            pin_pb2.HAL_PIN_DIR_IO: constants.HAL_IO,
        }

    def get_components(self) -> list[component_pb2.HalComponent]:
        with self._lock:
            return [comp.to_proto() for comp in self._components.values()]

    def create_component(
        self, request: linuxcnc_pb2.CreateComponentRequest
    ) -> component_pb2.HalComponent:
        name = request.name.strip()
        if not name:
            raise InvalidArgumentError("CreateComponentRequest.name must be non-empty.")

        with self._lock:
            if name in self._components or self._hal.component_exists(name):
                raise AlreadyExistsError(f"HAL component '{name}' already exists.")

            handle = self._hal.create_component(name)
            managed = _ManagedComponent(name=name, handle=handle)
            self._components[name] = managed
            return managed.to_proto()

    def ready_component(
        self, request: linuxcnc_pb2.ReadyComponentRequest
    ) -> component_pb2.HalComponent:
        name = request.name.strip()
        if not name:
            raise InvalidArgumentError("ReadyComponentRequest.name must be non-empty.")
        with self._lock:
            comp = self._components.get(name)
            if comp is None:
                raise NotFoundError(f"HAL component '{name}' not found.")
            comp.handle.ready()
            comp.ready = True
            return comp.to_proto()

    def unready_component(
        self, request: linuxcnc_pb2.UnreadyComponentRequest
    ) -> component_pb2.HalComponent:
        name = request.name.strip()
        if not name:
            raise InvalidArgumentError(
                "UnreadyComponentRequest.name must be non-empty."
            )
        with self._lock:
            comp = self._components.get(name)
            if comp is None:
                raise NotFoundError(f"HAL component '{name}' not found.")
            comp.handle.unready()
            comp.ready = False
            return comp.to_proto()

    def delete_component(
        self, request: linuxcnc_pb2.DeleteComponentRequest
    ) -> None:
        name = request.name.strip()
        if not name:
            raise InvalidArgumentError("DeleteComponentRequest.name must be non-empty.")
        with self._lock:
            comp = self._components.pop(name, None)
            if comp is None:
                raise NotFoundError(f"HAL component '{name}' not found.")
        comp.handle.exit()

    def get_pins(self, request: linuxcnc_pb2.GetPinsRequest) -> list[pin_pb2.HalPin]:
        comp_name = request.component_name.strip()
        with self._lock:
            if comp_name:
                comp = self._components.get(comp_name)
                if comp is None:
                    raise NotFoundError(f"HAL component '{comp_name}' not found.")
                return [p.to_proto() for p in comp.pins.values()]
            return [
                p.to_proto()
                for comp in self._components.values()
                for p in comp.pins.values()
            ]

    def create_pin(self, request: linuxcnc_pb2.CreatePinRequest) -> pin_pb2.HalPin:
        comp_name = request.component_name.strip()
        pin_name = request.name.strip()
        if not comp_name:
            raise InvalidArgumentError(
                "CreatePinRequest.component_name must be non-empty."
            )
        if not pin_name:
            raise InvalidArgumentError("CreatePinRequest.name must be non-empty.")
        if request.type not in self._pin_type_map:
            raise InvalidArgumentError(
                f"Invalid or unspecified HalPinType value: {request.type}"
            )
        if request.dir not in self._pin_dir_map:
            raise InvalidArgumentError(
                f"Invalid or unspecified HalPinDir value: {request.dir}"
            )

        initial_py_value: Any = None
        has_initial = request.HasField("initial_value") and (
            request.initial_value.WhichOneof("value") is not None
        )
        if has_initial:
            initial_py_value = _proto_value_to_python(
                request.initial_value, expected_type=request.type
            )

        hal_type = self._pin_type_map[request.type]
        hal_dir = self._pin_dir_map[request.dir]

        with self._lock:
            comp = self._components.get(comp_name)
            if comp is None:
                raise NotFoundError(f"HAL component '{comp_name}' not found.")
            if pin_name in comp.pins:
                raise AlreadyExistsError(
                    f"Pin '{pin_name}' already exists on component '{comp.name}'."
                )

            try:
                pin_handle = comp.handle.newpin(pin_name, hal_type, hal_dir)
                if has_initial:
                    pin_handle.set(initial_py_value)
            except FailedPreconditionError:
                raise
            except Exception as exc:
                raise FailedPreconditionError(
                    f"Failed to create HAL pin '{comp.name}.{pin_name}': {exc}"
                ) from exc

            managed_pin = _ManagedPin(
                name=pin_name,
                component_name=comp.name,
                proto_type=request.type,
                proto_dir=request.dir,
                handle=pin_handle,
            )
            comp.pins[pin_name] = managed_pin
            return managed_pin.to_proto()

    def _find_managed_pin_locked(self, full_name: str) -> _ManagedPin | None:
        if "." not in full_name:
            return None
        comp_name, pin_name = full_name.split(".", 1)
        comp = self._components.get(comp_name)
        if comp is None:
            return None
        return comp.pins.get(pin_name)

    def get_pin_value(
        self, request: linuxcnc_pb2.GetPinValueRequest
    ) -> pin_pb2.HalPinValue:
        full_name = request.pin_name.strip()
        if not full_name:
            raise InvalidArgumentError("GetPinValueRequest.pin_name must be non-empty.")

        with self._lock:
            managed = self._find_managed_pin_locked(full_name)
            if managed is not None:
                return _python_value_to_proto(
                    managed.handle.get(), managed.proto_type
                )

        return _python_value_to_proto(self._hal.get_value(full_name))

    def set_pin_value(self, request: linuxcnc_pb2.SetPinValueRequest) -> None:
        full_name = request.pin_name.strip()
        if not full_name:
            raise InvalidArgumentError("SetPinValueRequest.pin_name must be non-empty.")
        if not request.HasField("value"):
            raise InvalidArgumentError("SetPinValueRequest.value must be set.")

        with self._lock:
            managed = self._find_managed_pin_locked(full_name)
            if managed is not None:
                py_val = _proto_value_to_python(
                    request.value, expected_type=managed.proto_type
                )
                managed.handle.set(py_val)
                return

        py_val = _proto_value_to_python(request.value)
        formatted = (
            ("1" if py_val else "0") if isinstance(py_val, bool) else str(py_val)
        )
        self._hal.set_p(full_name, formatted)

    def shutdown(self) -> None:
        """Exit all managed HAL components cleanly on server shutdown."""
        with self._lock:
            components = list(self._components.values())
            self._components.clear()

        for comp in components:
            try:
                comp.handle.exit()
            except Exception:
                logger.exception("Error exiting HAL component '%s'", comp.name)
