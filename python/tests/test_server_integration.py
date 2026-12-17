"""End-to-end gRPC integration tests covering unary, streaming, INI, HAL & errors."""

from concurrent import futures
import threading
import unittest

import grpc

from proto.linuxcnc import linuxcnc_pb2, linuxcnc_pb2_grpc
from proto.linuxcnc.hal import pin_pb2
from proto.linuxcnc.status import common_pb2, message_pb2, motion_pb2, task_pb2
from python.backend.fake_backend import FakeBackend
from python.backend.interfaces import BackendUnavailableError, StatSnapshot
from python.server import create_server


class ServerIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = FakeBackend(
            initial_stat=StatSnapshot(joints=3, spindles=1, axis_mask=7),
            ini_entries={
                ("DISPLAY", "LATHE"): ["1"],
                ("HAL", "HALFILE"): ["core_sim.hal", "lathe.hal"],
            },
        )
        self.handle = create_server(
            backend=self.backend,
            host="127.0.0.1",
            port=0,
            max_workers=8,
            command_timeout=2.0,
            error_poll_interval_s=0.01,
        )
        self.handle.server.start()
        self.channel = grpc.insecure_channel(f"127.0.0.1:{self.handle.port}")
        self.stub = linuxcnc_pb2_grpc.LinuxCncStub(self.channel)

    def tearDown(self) -> None:
        self.channel.close()
        self.handle.stop(grace=1.0)
        self.backend.close()

    def test_status_commands_and_ini_roundtrip(self) -> None:
        DONE = common_pb2.COMMAND_RESULT_DONE
        self.assertEqual(
            self.stub.SetTaskState(
                linuxcnc_pb2.SetTaskStateRequest(
                    task_state=task_pb2.TASK_STATE_ON
                )
            ).result,
            DONE,
        )
        self.assertEqual(
            self.stub.SetTaskMode(
                linuxcnc_pb2.SetTaskModeRequest(task_mode=task_pb2.TASK_MODE_MDI)
            ).result,
            DONE,
        )
        self.assertEqual(
            self.stub.SetMotionMode(
                linuxcnc_pb2.SetMotionModeRequest(
                    motion_mode=motion_pb2.MOTION_MODE_TELEOP
                )
            ).result,
            DONE,
        )
        self.assertEqual(
            self.stub.SetFlood(linuxcnc_pb2.SetFloodRequest(enabled=True)).result,
            DONE,
        )
        self.assertEqual(
            self.stub.SendMdiCommand(
                linuxcnc_pb2.SendMdiCommandRequest(command="G0 X10")
            ).result,
            DONE,
        )

        status = self.stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest())
        self.assertEqual(status.task_status.task_state, task_pb2.TASK_STATE_ON)
        self.assertEqual(status.task_status.task_mode, task_pb2.TASK_MODE_MDI)
        self.assertEqual(status.task_status.command, "G0 X10")
        self.assertFalse(status.io_status.aux_status.estop)
        self.assertTrue(status.io_status.coolant_status.flood)
        self.assertEqual(
            status.motion_status.trajectory_status.mode,
            motion_pb2.TRAJECTORY_MODE_TELEOP,
        )

        # INI queries
        lathe = self.stub.GetIniValue(
            linuxcnc_pb2.GetIniValueRequest(section="DISPLAY", key="LATHE")
        )
        self.assertTrue(lathe.found)
        self.assertEqual(lathe.value, "1")

        halfiles = self.stub.GetIniValue(
            linuxcnc_pb2.GetIniValueRequest(section="HAL", key="HALFILE")
        )
        self.assertTrue(halfiles.found)
        self.assertEqual(list(halfiles.values), ["core_sim.hal", "lathe.hal"])

        missing = self.stub.GetIniValue(
            linuxcnc_pb2.GetIniValueRequest(section="DISPLAY", key="MISSING")
        )
        self.assertFalse(missing.found)

    def test_stream_status(self) -> None:
        stream = self.stub.StreamStatus(
            linuxcnc_pb2.StreamStatusRequest(interval_ms=20)
        )
        received = []
        for status in stream:
            received.append(status)
            if len(received) == 3:
                stream.cancel()
                break
        self.assertEqual(len(received), 3)
        self.assertEqual(
            received[0].motion_status.trajectory_status.joints, 3
        )

    def test_stream_errors_broadcast(self) -> None:
        stream = self.stub.StreamErrors(linuxcnc_pb2.StreamErrorsRequest())
        received: list[message_pb2.SystemMessage] = []

        def _consume() -> None:
            try:
                for msg in stream:
                    received.append(msg)
                    if len(received) == 2:
                        stream.cancel()
                        break
            except grpc.RpcError:
                pass

        consumer = threading.Thread(target=_consume)
        consumer.start()

        self.backend.error.push(
            self.backend.constants.OPERATOR_ERROR, "limit tripped"
        )
        self.backend.error.push(
            self.backend.constants.OPERATOR_TEXT, "homed ok"
        )
        consumer.join(timeout=3.0)
        self.assertFalse(consumer.is_alive())
        self.assertEqual(
            [(m.type, m.message) for m in received],
            [
                (message_pb2.MESSAGE_TYPE_OPERATOR_ERROR, "limit tripped"),
                (message_pb2.MESSAGE_TYPE_OPERATOR_TEXT, "homed ok"),
            ],
        )

    def test_hal_lifecycle_rpcs(self) -> None:
        comp = self.stub.CreateComponent(
            linuxcnc_pb2.CreateComponentRequest(name="mpg")
        )
        self.assertEqual(comp.name, "mpg")
        self.assertFalse(comp.ready)

        pin = self.stub.CreatePin(
            linuxcnc_pb2.CreatePinRequest(
                component_name="mpg",
                name="wheel-scale",
                type=pin_pb2.HAL_PIN_TYPE_FLOAT,
                dir=pin_pb2.HAL_PIN_DIR_OUT,
                initial_value=pin_pb2.HalPinValue(float_value=0.1),
            )
        )
        self.assertAlmostEqual(pin.value.float_value, 0.1)

        ready = self.stub.ReadyComponent(
            linuxcnc_pb2.ReadyComponentRequest(name="mpg")
        )
        self.assertTrue(ready.ready)

        self.stub.SetPinValue(
            linuxcnc_pb2.SetPinValueRequest(
                pin_name="mpg.wheel-scale",
                value=pin_pb2.HalPinValue(float_value=1.0),
            )
        )
        val = self.stub.GetPinValue(
            linuxcnc_pb2.GetPinValueRequest(pin_name="mpg.wheel-scale")
        )
        self.assertAlmostEqual(val.value.float_value, 1.0)

        self.stub.DeleteComponent(
            linuxcnc_pb2.DeleteComponentRequest(name="mpg")
        )
        comps = self.stub.GetComponents(linuxcnc_pb2.GetComponentsRequest())
        self.assertEqual(len(comps.components), 0)

    def test_grpc_error_status_mapping(self) -> None:
        # INVALID_ARGUMENT on unset proto3 enum (safety)
        with self.assertRaises(grpc.RpcError) as ctx:
            self.stub.SetAuto(linuxcnc_pb2.SetAutoRequest())
        self.assertEqual(ctx.exception.code(), grpc.StatusCode.INVALID_ARGUMENT)

        # NOT_FOUND on empty error queue
        with self.assertRaises(grpc.RpcError) as ctx:
            self.stub.ReadError(linuxcnc_pb2.ReadErrorRequest())
        self.assertEqual(ctx.exception.code(), grpc.StatusCode.NOT_FOUND)

        # DEADLINE_EXCEEDED on timeout
        self.backend.command.next_result = -1
        with self.assertRaises(grpc.RpcError) as ctx:
            self.stub.TaskAbort(linuxcnc_pb2.TaskAbortRequest())
        self.assertEqual(ctx.exception.code(), grpc.StatusCode.DEADLINE_EXCEEDED)

        # UNAVAILABLE on backend error
        self.backend.stat.poll_error = BackendUnavailableError("linuxcnc stopped")
        with self.assertRaises(grpc.RpcError) as ctx:
            self.stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest())
        self.assertEqual(ctx.exception.code(), grpc.StatusCode.UNAVAILABLE)

    def test_concurrent_rpcs(self) -> None:
        def _poll(_i: int) -> int:
            status = self.stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest())
            return status.motion_status.trajectory_status.joints

        with futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_poll, range(20)))
        self.assertEqual(results, [3] * 20)


if __name__ == "__main__":
    unittest.main()
