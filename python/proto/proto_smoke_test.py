"""Smoke test verifying `@linuxcnc_proto` native Python protobuf & gRPC stubs."""

import unittest

import grpc

from proto.linuxcnc import linuxcnc_pb2, linuxcnc_pb2_grpc
from proto.linuxcnc.hal import component_pb2, pin_pb2
from proto.linuxcnc.status import (
    common_pb2,
    io_pb2,
    message_pb2,
    motion_pb2,
    task_pb2,
)


class ProtoSmokeTest(unittest.TestCase):
    def test_imports_and_clean_v2_symbols(self) -> None:
        self.assertIsNotNone(grpc.StatusCode.OK)
        self.assertTrue(hasattr(linuxcnc_pb2_grpc, "LinuxCncServicer"))
        self.assertTrue(hasattr(linuxcnc_pb2_grpc, "LinuxCncStub"))
        self.assertTrue(
            hasattr(linuxcnc_pb2_grpc, "add_LinuxCncServicer_to_server")
        )

        status = linuxcnc_pb2.CncStatus(
            task_status=task_pb2.TaskStatus(
                task_mode=task_pb2.TASK_MODE_MANUAL,
                task_state=task_pb2.TASK_STATE_ESTOP,
                program_units=common_pb2.LENGTH_UNIT_MM,
                g5x_offset=common_pb2.Position(x=1.0, y=2.0, z=3.0),
                command_state=common_pb2.COMMAND_RESULT_DONE,
            ),
            io_status=io_pb2.IoStatus(
                tool_status=io_pb2.ToolStatus(
                    tool_in_spindle=1,
                    tool_table=[io_pb2.ToolEntry(id=1, diameter=6.0)],
                ),
                coolant_status=io_pb2.CoolantStatus(flood=True),
                aux_status=io_pb2.AuxStatus(estop=True),
                lube_status=io_pb2.LubeStatus(on=True, level=1),
            ),
            motion_status=motion_pb2.MotionStatus(
                trajectory_status=motion_pb2.TrajectoryStatus(
                    mode=motion_pb2.TRAJECTORY_MODE_FREE
                ),
                joint_status=[
                    motion_pb2.JointStatus(
                        joint_type=motion_pb2.JOINT_TYPE_LINEAR, homed=True
                    )
                ],
                axis_status=[motion_pb2.AxisStatus(velocity=5.0)],
                spindle_status=[
                    motion_pb2.SpindleStatus(
                        direction=motion_pb2.SPINDLE_DIRECTION_FORWARD
                    )
                ],
            ),
        )
        self.assertEqual(status.task_status.task_mode, task_pb2.TASK_MODE_MANUAL)
        self.assertEqual(task_pb2.AUTO_MODE_UNSPECIFIED, 0)
        self.assertEqual(motion_pb2.JOG_MODE_UNSPECIFIED, 0)
        self.assertEqual(motion_pb2.MOTION_MODE_UNSPECIFIED, 0)
        self.assertEqual(message_pb2.MESSAGE_TYPE_UNSPECIFIED, 0)
        self.assertEqual(component_pb2.HalComponent(name="c", ready=True).name, "c")
        self.assertEqual(pin_pb2.HAL_PIN_TYPE_FLOAT, 2)


if __name__ == "__main__":
    unittest.main()
