"""2D G-code previewer turning LinuxCNC `gcode.parse` canon callbacks into `Scene2D` protos."""

from __future__ import annotations

import logging
import math
import os
import tempfile
from typing import Any

from proto.linuxcnc import linuxcnc_pb2
from proto.linuxcnc.preview import scene_2d_pb2
from proto.linuxcnc.status import common_pb2
from python.backend.interfaces import (
    BackendUnavailableError,
    IniChannel,
    InvalidArgumentError,
    NotFoundError,
    StatChannel,
)

logger = logging.getLogger(__name__)

# LinuxCNC canonical plane constants (canon.hh: CANON_PLANE_XY=1, YZ=2, XZ=3)
CANON_PLANE_XY = 1
CANON_PLANE_YZ = 2
CANON_PLANE_XZ = 3

# LinuxCNC canonical units constants (canon.hh: CANON_UNITS_INCHES=1, MM=2, CM=3)
CANON_UNITS_INCHES = 1
CANON_UNITS_MM = 2
CANON_UNITS_CM = 3

_EPS = 1e-9
_TWO_PI = 2.0 * math.pi


def _normalize_angle(angle: float) -> float:
    """Wrap angle to (-pi, pi]."""
    a = math.fmod(angle, _TWO_PI)
    if a <= -math.pi:
        a += _TWO_PI
    elif a > math.pi:
        a -= _TWO_PI
    return a


class _BoundsTracker:
    """Tracks min/max 2D extents across lines and arcs."""

    def __init__(self) -> None:
        self._has_points = False
        self.min_x = 0.0
        self.max_x = 0.0
        self.min_y = 0.0
        self.max_y = 0.0

    def include_point(self, x: float, y: float) -> None:
        if not self._has_points:
            self.min_x = self.max_x = x
            self.min_y = self.max_y = y
            self._has_points = True
        else:
            if x < self.min_x:
                self.min_x = x
            if x > self.max_x:
                self.max_x = x
            if y < self.min_y:
                self.min_y = y
            if y > self.max_y:
                self.max_y = y

    def include_arc(
        self,
        cx: float,
        cy: float,
        radius: float,
        start_angle: float,
        sweep_angle: float,
    ) -> None:
        self.include_point(
            cx + radius * math.cos(start_angle),
            cy + radius * math.sin(start_angle),
        )
        end_angle = start_angle + sweep_angle
        self.include_point(
            cx + radius * math.cos(end_angle),
            cy + radius * math.sin(end_angle),
        )
        if abs(sweep_angle) >= _TWO_PI - _EPS:
            self.include_point(cx + radius, cy)
            self.include_point(cx - radius, cy)
            self.include_point(cx, cy + radius)
            self.include_point(cx, cy - radius)
            return

        lo = min(start_angle, end_angle)
        hi = max(start_angle, end_angle)
        # Check cardinal angles k * (pi/2) lying strictly inside [lo, hi]
        k_start = math.ceil(lo / (math.pi / 2.0))
        k_end = math.floor(hi / (math.pi / 2.0))
        for k in range(k_start, k_end + 1):
            theta = k * (math.pi / 2.0)
            self.include_point(
                cx + radius * math.cos(theta),
                cy + radius * math.sin(theta),
            )

    def to_proto(self) -> scene_2d_pb2.Bounds2D:
        return scene_2d_pb2.Bounds2D(
            min_x=self.min_x,
            max_x=self.max_x,
            min_y=self.min_y,
            max_y=self.max_y,
        )


class ProtoCanon:
    """LinuxCNC `gcode.parse` canon receiver that builds a `Scene2D` proto."""

    def __init__(
        self,
        plane: int = scene_2d_pb2.PLANE_XZ,
        parameter_file: str = "",
        initial_units: int = common_pb2.LENGTH_UNIT_MM,
    ) -> None:
        self.plane = (
            plane
            if plane != scene_2d_pb2.PLANE_UNSPECIFIED
            else scene_2d_pb2.PLANE_XZ
        )
        self.parameter_file = parameter_file
        self.units = initial_units
        self.canon_plane = (
            CANON_PLANE_XZ if self.plane == scene_2d_pb2.PLANE_XZ else CANON_PLANE_XY
        )
        self.current_pos: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self.g5x_offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self.g92_offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self.tool_offset_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self.xy_rotation_rad: float = 0.0
        self.current_line: int = 0
        self.current_tool: int = 0
        self._tool_table: dict[int, tuple[float, ...]] = {}
        self._bounds = _BoundsTracker()
        self._primitives: list[scene_2d_pb2.PathPrimitive] = []
        self._diagnostics: list[scene_2d_pb2.ParseDiagnostic] = []

    # ---- Projection & coordinate helpers ----

    def _to_world(self, x: float, y: float, z: float) -> tuple[float, float, float]:
        if abs(self.xy_rotation_rad) > _EPS:
            c = math.cos(self.xy_rotation_rad)
            s = math.sin(self.xy_rotation_rad)
            rx = x * c - y * s
            ry = x * s + y * c
        else:
            rx, ry = x, y
        return (
            rx + self.g5x_offset[0] + self.g92_offset[0] + self.tool_offset_xyz[0],
            ry + self.g5x_offset[1] + self.g92_offset[1] + self.tool_offset_xyz[1],
            z + self.g5x_offset[2] + self.g92_offset[2] + self.tool_offset_xyz[2],
        )

    def _project(self, x: float, y: float, z: float) -> tuple[float, float]:
        if self.plane == scene_2d_pb2.PLANE_XY:
            return (x, y)
        if self.plane == scene_2d_pb2.PLANE_YZ:
            return (y, z)
        # PLANE_XZ (lathe default)
        return (x, z)

    def _emit_line(
        self,
        end_xyz: tuple[float, float, float],
        move_type: int,
    ) -> None:
        sx, sy = self._project(*self.current_pos)
        ex, ey = self._project(*end_xyz)
        self.current_pos = end_xyz
        if math.hypot(ex - sx, ey - sy) <= _EPS:
            return
        self._bounds.include_point(sx, sy)
        self._bounds.include_point(ex, ey)
        self._primitives.append(
            scene_2d_pb2.PathPrimitive(
                line_number=max(0, self.current_line),
                move_type=move_type,
                tool_number=self.current_tool,
                line=scene_2d_pb2.Line2D(
                    start=scene_2d_pb2.Point2D(x=sx, y=sy),
                    end=scene_2d_pb2.Point2D(x=ex, y=ey),
                ),
            )
        )

    # ---- LinuxCNC `gcode.parse` canon callbacks ----

    def next_line(self, st: Any) -> None:
        self.current_line = int(getattr(st, "sequence_number", 0))

    def select_plane(self, plane: int) -> None:
        self.canon_plane = int(plane)

    def use_length_units(self, units: int) -> None:
        if units == CANON_UNITS_INCHES:
            self.units = common_pb2.LENGTH_UNIT_IN
        elif units == CANON_UNITS_MM:
            self.units = common_pb2.LENGTH_UNIT_MM
        elif units == CANON_UNITS_CM:
            self.units = common_pb2.LENGTH_UNIT_CM

    def set_g5x_offset(
        self, index: int, x: float, y: float, z: float, *rest: float
    ) -> None:
        self.g5x_offset = (float(x), float(y), float(z))

    def set_g92_offset(self, x: float, y: float, z: float, *rest: float) -> None:
        self.g92_offset = (float(x), float(y), float(z))

    def set_xy_rotation(self, theta: float) -> None:
        self.xy_rotation_rad = math.radians(float(theta))

    def tool_offset(
        self, xo: float, yo: float, zo: float, *rest: float
    ) -> None:
        self.tool_offset_xyz = (float(xo), float(yo), float(zo))

    def change_tool(self, pocket: int) -> None:
        self.current_tool = int(pocket)

    def select_tool(self, tool: int) -> None:
        self.current_tool = int(tool)

    def get_tool(self, pocket: int) -> tuple[float, ...]:
        return self._tool_table.get(
            int(pocket), (-1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0)
        )

    def get_external_angular_units(self) -> float:
        return 1.0

    def get_external_length_units(self) -> float:
        return 1.0

    def get_axis_mask(self) -> int:
        # XYZ mask (bits 0, 1, 2)
        return 0x7

    def get_block_delete(self) -> bool:
        return False

    def check_abort(self) -> bool:
        return False

    def straight_traverse(
        self, x: float, y: float, z: float, *rest: float
    ) -> None:
        self._emit_line(
            self._to_world(float(x), float(y), float(z)),
            scene_2d_pb2.MOVE_TYPE_TRAVERSE,
        )

    def straight_feed(
        self, x: float, y: float, z: float, *rest: float
    ) -> None:
        self._emit_line(
            self._to_world(float(x), float(y), float(z)),
            scene_2d_pb2.MOVE_TYPE_FEED,
        )

    def straight_probe(
        self, x: float, y: float, z: float, *rest: float
    ) -> None:
        self._emit_line(
            self._to_world(float(x), float(y), float(z)),
            scene_2d_pb2.MOVE_TYPE_PROBE,
        )

    def rigid_tap(self, x: float, y: float, z: float) -> None:
        start = self.current_pos
        target = self._to_world(float(x), float(y), float(z))
        self._emit_line(target, scene_2d_pb2.MOVE_TYPE_THREADING)
        self._emit_line(start, scene_2d_pb2.MOVE_TYPE_THREADING)

    def arc_feed(
        self,
        first_end: float,
        second_end: float,
        first_axis: float,
        second_axis: float,
        rotation: int,
        axis_end_point: float,
        *rest: float,
    ) -> None:
        # Map canonical (first, second, third) axes back to (x, y, z)
        if self.canon_plane == CANON_PLANE_XY:
            end_xyz = self._to_world(
                float(first_end), float(second_end), float(axis_end_point)
            )
            center_xyz = self._to_world(
                float(first_axis), float(second_axis), float(axis_end_point)
            )
            same_plane = self.plane == scene_2d_pb2.PLANE_XY
            invert_handedness = False
        elif self.canon_plane == CANON_PLANE_XZ:
            # In LinuxCNC G18 (XZ), first_axis = Z, second_axis = X, third = Y.
            end_xyz = self._to_world(
                float(second_end), float(axis_end_point), float(first_end)
            )
            center_xyz = self._to_world(
                float(second_axis), float(axis_end_point), float(first_axis)
            )
            same_plane = self.plane == scene_2d_pb2.PLANE_XZ
            # (Z, X) -> (X, Z) swaps axes, inverting CCW/CW orientation.
            invert_handedness = True
        else:
            # CANON_PLANE_YZ: first_axis = Y, second_axis = Z, third = X.
            end_xyz = self._to_world(
                float(axis_end_point), float(first_end), float(second_end)
            )
            center_xyz = self._to_world(
                float(axis_end_point), float(first_axis), float(second_axis)
            )
            same_plane = self.plane == scene_2d_pb2.PLANE_YZ
            invert_handedness = False

        if not same_plane:
            # Out-of-plane arc projects as a straight segment on this 2D plane.
            self._emit_line(end_xyz, scene_2d_pb2.MOVE_TYPE_FEED)
            return

        sx, sy = self._project(*self.current_pos)
        ex, ey = self._project(*end_xyz)
        cx, cy = self._project(*center_xyz)
        self.current_pos = end_xyz

        radius = math.hypot(sx - cx, sy - cy)
        if radius <= _EPS:
            return

        start_angle = math.atan2(sy - cy, sx - cx)
        end_angle = math.atan2(ey - cy, ex - cx)

        # Effective direction in our projected 2D (x, y) plane:
        # ccw > 0 means positive sweep_angle_rad, ccw < 0 means negative sweep_angle_rad.
        rot = int(rotation)
        if rot == 0:
            return
        turns = abs(rot)
        is_ccw = (rot > 0) != invert_handedness

        delta = _normalize_angle(end_angle - start_angle)
        if math.hypot(ex - sx, ey - sy) <= _EPS:
            sweep = _TWO_PI * turns if is_ccw else -_TWO_PI * turns
        elif is_ccw:
            if delta <= 0.0:
                delta += _TWO_PI
            sweep = delta + _TWO_PI * (turns - 1)
        else:
            if delta >= 0.0:
                delta -= _TWO_PI
            sweep = delta - _TWO_PI * (turns - 1)

        self._bounds.include_arc(cx, cy, radius, start_angle, sweep)
        self._primitives.append(
            scene_2d_pb2.PathPrimitive(
                line_number=max(0, self.current_line),
                move_type=scene_2d_pb2.MOVE_TYPE_FEED,
                tool_number=self.current_tool,
                arc=scene_2d_pb2.Arc2D(
                    start=scene_2d_pb2.Point2D(x=sx, y=sy),
                    end=scene_2d_pb2.Point2D(x=ex, y=ey),
                    center=scene_2d_pb2.Point2D(x=cx, y=cy),
                    radius=radius,
                    start_angle_rad=start_angle,
                    sweep_angle_rad=sweep,
                ),
            )
        )

    def comment(self, msg: str) -> None:
        pass

    def message(self, msg: str) -> None:
        self._diagnostics.append(
            scene_2d_pb2.ParseDiagnostic(
                line_number=max(0, self.current_line),
                message=str(msg),
                is_error=False,
            )
        )

    def add_error(self, line_number: int, message: str) -> None:
        self._diagnostics.append(
            scene_2d_pb2.ParseDiagnostic(
                line_number=max(0, line_number),
                message=message,
                is_error=True,
            )
        )

    # Ignore unused canonical callbacks gracefully (spindle, coolant, dwell, feedrate, etc.)
    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: None

    def build_scene(self) -> scene_2d_pb2.Scene2D:
        return scene_2d_pb2.Scene2D(
            plane=self.plane,
            units=self.units,
            bounds=self._bounds.to_proto(),
            primitives=self._primitives,
            diagnostics=self._diagnostics,
        )


class GCodePreviewer:
    """Parses G-code files or raw text into `Scene2D` using LinuxCNC's `gcode` module."""

    def __init__(
        self,
        ini_channel: IniChannel,
        stat_channel: StatChannel | None = None,
        gcode_module: Any | None = None,
    ) -> None:
        self._ini_channel = ini_channel
        self._stat_channel = stat_channel
        self._gcode_module = gcode_module

    def _load_gcode_module(self) -> Any:
        if self._gcode_module is not None:
            return self._gcode_module
        try:
            import gcode  # type: ignore[import-not-found]
        except ImportError as exc:
            raise BackendUnavailableError(
                "LinuxCNC 'gcode' Python module is not installed in this environment"
            ) from exc
        self._gcode_module = gcode
        return gcode

    def preview(
        self, request: linuxcnc_pb2.PreviewGCodeRequest
    ) -> scene_2d_pb2.Scene2D:
        source_kind = request.WhichOneof("source")
        if source_kind not in ("file_path", "gcode_content"):
            raise InvalidArgumentError(
                "PreviewGCodeRequest must specify either file_path or gcode_content"
            )

        gcode_mod = self._load_gcode_module()
        plane = (
            request.plane
            if request.plane != scene_2d_pb2.PLANE_UNSPECIFIED
            else scene_2d_pb2.PLANE_XZ
        )

        def _ini_first(section: str, key: str) -> str | None:
            values = self._ini_channel.findall(section, key)
            return values[0] if values else None

        # Determine initial units and startup code from INI if available
        units_str = (_ini_first("TRAJ", "LINEAR_UNITS") or "mm").lower()
        is_metric = units_str in ("mm", "metric")
        unitcode = "G21" if is_metric else "G20"
        initial_units = (
            common_pb2.LENGTH_UNIT_MM if is_metric else common_pb2.LENGTH_UNIT_IN
        )
        initcode = _ini_first("RS274NGC", "RS274NGC_STARTUP_CODE") or ""
        parameter_file = _ini_first("RS274NGC", "PARAMETER_FILE") or ""

        canon = ProtoCanon(
            plane=plane,
            parameter_file=parameter_file,
            initial_units=initial_units,
        )

        temp_path: str | None = None
        try:
            if source_kind == "file_path":
                target_path = request.file_path
                if not target_path or not os.path.isfile(target_path):
                    raise NotFoundError(f"G-code file not found: {target_path}")
            else:
                fd, temp_path = tempfile.mkstemp(prefix="ktcnc_preview_", suffix=".ngc")
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(request.gcode_content)
                target_path = temp_path

            result, last_seq = gcode_mod.parse(target_path, canon, unitcode, initcode)
            min_error = getattr(gcode_mod, "MIN_ERROR", 3)
            if result > min_error:
                err_text = (
                    gcode_mod.strerror(result)
                    if hasattr(gcode_mod, "strerror")
                    else f"G-code parse error code {result}"
                )
                canon.add_error(int(last_seq), str(err_text))
        finally:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

        return canon.build_scene()
