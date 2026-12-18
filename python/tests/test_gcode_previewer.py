"""Unit and gRPC integration tests for `ProtoCanon` and `GCodePreviewer`."""

from __future__ import annotations

import math
import os
import tempfile
from types import SimpleNamespace
import unittest

import grpc

from proto.linuxcnc import linuxcnc_pb2, linuxcnc_pb2_grpc
from proto.linuxcnc.preview import scene_2d_pb2
from proto.linuxcnc.status import common_pb2
from python.backend.fake_backend import FakeBackend
from python.backend.interfaces import InvalidArgumentError, NotFoundError
from python.preview.gcode_previewer import (
    CANON_PLANE_XY,
    CANON_PLANE_XZ,
    CANON_UNITS_INCHES,
    GCodePreviewer,
    ProtoCanon,
)
from python.server import create_server


class _FakeGcodeModule:
    MIN_ERROR = 3

    def __init__(self, fail_code: int = 0, fail_line: int = 0) -> None:
        self.fail_code = fail_code
        self.fail_line = fail_line
        self.parsed_files: list[str] = []

    def strerror(self, code: int) -> str:
        return f"Simulated gcode error {code}"

    def parse(self, filename: str, canon: ProtoCanon, unitcode: str, initcode: str):
        self.parsed_files.append(filename)
        canon.select_plane(CANON_PLANE_XZ)
        canon.change_tool(3)
        canon.next_line(SimpleNamespace(sequence_number=1))
        canon.straight_traverse(10.0, 0.0, 5.0)
        canon.next_line(SimpleNamespace(sequence_number=2))
        canon.straight_feed(10.0, 0.0, -20.0)
        canon.next_line(SimpleNamespace(sequence_number=3))
        # G18 XZ quarter-circle arc from (X=10, Z=-20) to (X=15, Z=-25), center (X=15, Z=-20)
        # In LinuxCNC G18: first=Z, second=X, third=Y
        canon.arc_feed(-25.0, 15.0, -20.0, 15.0, -1, 0.0)
        return (self.fail_code, self.fail_line)


class ProtoCanonTest(unittest.TestCase):
    def test_lathe_xz_lines_and_bounds(self) -> None:
        canon = ProtoCanon(plane=scene_2d_pb2.PLANE_XZ)
        canon.change_tool(2)
        canon.next_line(SimpleNamespace(sequence_number=10))
        canon.straight_traverse(20.0, 0.0, 2.0)
        canon.next_line(SimpleNamespace(sequence_number=11))
        canon.straight_feed(20.0, 0.0, -30.0)

        scene = canon.build_scene()
        self.assertEqual(scene.plane, scene_2d_pb2.PLANE_XZ)
        self.assertEqual(scene.units, common_pb2.LENGTH_UNIT_MM)
        self.assertEqual(len(scene.primitives), 2)

        p0 = scene.primitives[0]
        self.assertEqual(p0.line_number, 10)
        self.assertEqual(p0.move_type, scene_2d_pb2.MOVE_TYPE_TRAVERSE)
        self.assertEqual(p0.tool_number, 2)
        self.assertAlmostEqual(p0.line.start.x, 0.0)
        self.assertAlmostEqual(p0.line.start.y, 0.0)
        self.assertAlmostEqual(p0.line.end.x, 20.0)
        self.assertAlmostEqual(p0.line.end.y, 2.0)

        p1 = scene.primitives[1]
        self.assertEqual(p1.line_number, 11)
        self.assertEqual(p1.move_type, scene_2d_pb2.MOVE_TYPE_FEED)
        self.assertAlmostEqual(p1.line.end.x, 20.0)
        self.assertAlmostEqual(p1.line.end.y, -30.0)

        self.assertAlmostEqual(scene.bounds.min_x, 0.0)
        self.assertAlmostEqual(scene.bounds.max_x, 20.0)
        self.assertAlmostEqual(scene.bounds.min_y, -30.0)
        self.assertAlmostEqual(scene.bounds.max_y, 2.0)

    def test_xy_semicircle_arc_angles_and_cardinal_bounds(self) -> None:
        canon = ProtoCanon(plane=scene_2d_pb2.PLANE_XY)
        canon.select_plane(CANON_PLANE_XY)
        canon.use_length_units(CANON_UNITS_INCHES)
        canon.straight_traverse(10.0, 0.0, 0.0)
        # CCW semicircle from (10, 0) to (-10, 0) around (0, 0) -> passes through (0, +10)
        canon.arc_feed(-10.0, 0.0, 0.0, 0.0, 1, 0.0)

        scene = canon.build_scene()
        self.assertEqual(scene.units, common_pb2.LENGTH_UNIT_IN)
        arc = scene.primitives[1].arc
        self.assertAlmostEqual(arc.radius, 10.0)
        self.assertAlmostEqual(arc.start_angle_rad, 0.0)
        self.assertAlmostEqual(arc.sweep_angle_rad, math.pi)
        # Cardinal extremum at (0, +10) must be included in bounds
        self.assertAlmostEqual(scene.bounds.min_x, -10.0)
        self.assertAlmostEqual(scene.bounds.max_x, 10.0)
        self.assertAlmostEqual(scene.bounds.max_y, 10.0)


class GCodePreviewerTest(unittest.TestCase):
    def test_preview_gcode_content_and_parse_error_diagnostic(self) -> None:
        backend = FakeBackend()
        fake_gcode = _FakeGcodeModule(fail_code=5, fail_line=42)
        previewer = GCodePreviewer(backend.ini, backend.stat, gcode_module=fake_gcode)

        req = linuxcnc_pb2.PreviewGCodeRequest(
            gcode_content="G0 X10 Z5\nG1 Z-20 F0.2\n",
            plane=scene_2d_pb2.PLANE_XZ,
        )
        scene = previewer.preview(req)

        self.assertEqual(len(scene.primitives), 3)
        self.assertEqual(scene.primitives[2].WhichOneof("geometry"), "arc")
        self.assertAlmostEqual(scene.primitives[2].arc.radius, 5.0)
        self.assertEqual(len(scene.diagnostics), 1)
        self.assertTrue(scene.diagnostics[0].is_error)
        self.assertEqual(scene.diagnostics[0].line_number, 42)
        # Temp file was cleaned up
        self.assertFalse(os.path.exists(fake_gcode.parsed_files[0]))

    def test_preview_missing_source_and_missing_file(self) -> None:
        backend = FakeBackend()
        previewer = GCodePreviewer(
            backend.ini, backend.stat, gcode_module=_FakeGcodeModule()
        )

        with self.assertRaises(InvalidArgumentError):
            previewer.preview(linuxcnc_pb2.PreviewGCodeRequest())

        with self.assertRaises(NotFoundError):
            previewer.preview(
                linuxcnc_pb2.PreviewGCodeRequest(file_path="/nonexistent/part.ngc")
            )

    def test_preview_grpc_integration(self) -> None:
        backend = FakeBackend()
        handle = create_server(
            backend,
            host="127.0.0.1",
            port=0,
            gcode_module=_FakeGcodeModule(),
        )
        handle.server.start()
        try:
            with grpc.insecure_channel(f"127.0.0.1:{handle.port}") as channel:
                stub = linuxcnc_pb2_grpc.LinuxCncStub(channel)
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".ngc", delete=False
                ) as f:
                    f.write("G0 X10 Z5\n")
                    tmp_path = f.name
                try:
                    scene = stub.PreviewGCode(
                        linuxcnc_pb2.PreviewGCodeRequest(
                            file_path=tmp_path,
                            plane=scene_2d_pb2.PLANE_XZ,
                        )
                    )
                    self.assertEqual(len(scene.primitives), 3)
                    self.assertEqual(scene.primitives[0].tool_number, 3)
                finally:
                    os.unlink(tmp_path)
        finally:
            handle.stop(grace=0.5)


if __name__ == "__main__":
    unittest.main()
