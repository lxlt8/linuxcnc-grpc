"""End-to-end live gRPC smoke client for validating against a running LinuxCNC sim."""

from __future__ import annotations

import argparse
import sys
import threading
import time

import grpc

from proto.linuxcnc import linuxcnc_pb2, linuxcnc_pb2_grpc
from proto.linuxcnc.hal import pin_pb2
from proto.linuxcnc.status import common_pb2, message_pb2, motion_pb2, task_pb2


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _wait_for(
    predicate,
    timeout_s: float = 10.0,
    interval_s: float = 0.05,
    desc: str = "condition",
) -> None:
    deadline = time.monotonic() + timeout_s
    last_exc: Exception | None = None
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except Exception as exc:
            last_exc = exc
        time.sleep(interval_s)
    detail = f" (last error: {last_exc})" if last_exc else ""
    raise TimeoutError(f"Timed out waiting for {desc} after {timeout_s}s{detail}")


def run_smoke_test(target: str) -> None:
    channel = grpc.insecure_channel(target)
    stub = linuxcnc_pb2_grpc.LinuxCncStub(channel)

    try:
        # 1. Wait for ReadStatus to succeed against live LinuxCNC
        print("[1/9] Checking ReadStatus...")
        _wait_for(
            lambda: stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest()).motion_status.trajectory_status.joints > 0,
            timeout_s=15.0,
            desc="initial ReadStatus",
        )
        status = stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest())
        traj = status.motion_status.trajectory_status
        print(
            f"      Connected! joints={traj.joints}, spindles={traj.spindles}, "
            f"axis_mask=0x{traj.axis_mask:x}, ini={status.task_status.ini_filename}, "
            f"tools={len(status.io_status.tool_status.tool_table)}"
        )
        _assert(status.task_status.ini_filename != "", "ini_filename should be set")
        _assert(
            len(status.motion_status.joint_status) >= traj.joints,
            "joint_status should include all joints",
        )
        _assert(
            status.motion_status.joint_status[0].joint_type
            == motion_pb2.JOINT_TYPE_LINEAR,
            f"expected linear joint 0, got {status.motion_status.joint_status[0].joint_type}",
        )

        # 2. GetIniValue
        print("[2/9] Checking GetIniValue...")
        machine = stub.GetIniValue(
            linuxcnc_pb2.GetIniValueRequest(section="EMC", key="MACHINE")
        )
        _assert(machine.found and machine.value != "", "EMC/MACHINE should be found")
        print(f"      EMC/MACHINE = {machine.value!r}")

        # 3. StreamStatus
        print("[3/9] Checking StreamStatus...")
        stream = stub.StreamStatus(
            linuxcnc_pb2.StreamStatusRequest(interval_ms=30)
        )
        frames = 0
        for _frame in stream:
            frames += 1
            if frames >= 3:
                stream.cancel()
                break
        _assert(frames == 3, f"expected 3 status frames, got {frames}")

        # 4. E-Stop Reset -> Machine On
        print("[4/9] Bringing machine out of E-Stop and powering ON...")
        r = stub.SetTaskState(
            linuxcnc_pb2.SetTaskStateRequest(
                task_state=task_pb2.TASK_STATE_ESTOP_RESET
            )
        )
        _assert(r.result == common_pb2.COMMAND_RESULT_DONE, f"ESTOP_RESET failed: {r}")
        r = stub.SetTaskState(
            linuxcnc_pb2.SetTaskStateRequest(task_state=task_pb2.TASK_STATE_ON)
        )
        _assert(r.result == common_pb2.COMMAND_RESULT_DONE, f"STATE_ON failed: {r}")
        _wait_for(
            lambda: stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest()).task_status.task_state
            == task_pb2.TASK_STATE_ON,
            desc="TASK_STATE_ON",
        )
        status = stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest())
        _assert(not status.io_status.aux_status.estop, "estop should be False")

        # 5. Home all joints
        print("[5/9] Homing all joints...")
        stub.SetTaskMode(
            linuxcnc_pb2.SetTaskModeRequest(task_mode=task_pb2.TASK_MODE_MANUAL)
        )
        r = stub.HomeAxis(linuxcnc_pb2.HomeAxisRequest(joint_number=-1))
        _assert(r.result == common_pb2.COMMAND_RESULT_DONE, f"HomeAxis failed: {r}")
        _wait_for(
            lambda: all(
                j.homed
                for j in stub.ReadStatus(
                    linuxcnc_pb2.ReadStatusRequest()
                ).motion_status.joint_status[:traj.joints]
            ),
            timeout_s=15.0,
            desc="all joints homed",
        )
        print("      All joints homed!")

        # 6. Motion mode + Jog incremental + JogStop
        print("[6/9] Testing Teleop mode & incremental jog...")
        stub.SetMotionMode(
            linuxcnc_pb2.SetMotionModeRequest(
                motion_mode=motion_pb2.MOTION_MODE_TELEOP
            )
        )
        r = stub.JogIncremental(
            linuxcnc_pb2.JogIncrementalRequest(
                jog_mode=motion_pb2.JOG_MODE_AXIS,
                joint_or_axis=0,
                velocity=1.0,
                step_size=0.1,
            )
        )
        _assert(r.result == common_pb2.COMMAND_RESULT_DONE, f"JogIncremental failed: {r}")
        _wait_for(
            lambda: stub.ReadStatus(
                linuxcnc_pb2.ReadStatusRequest()
            ).motion_status.trajectory_status.in_position,
            desc="jog in_position",
        )
        stub.JogStop(
            linuxcnc_pb2.JogStopRequest(
                jog_mode=motion_pb2.JOG_MODE_AXIS, joint_or_axis=0
            )
        )

        # 7. MDI move + Coolant + Overrides + Spindle + Tool table
        print("[7/9] Testing MDI move, coolant, overrides, spindle, tool table...")
        stub.SetTaskMode(
            linuxcnc_pb2.SetTaskModeRequest(task_mode=task_pb2.TASK_MODE_MDI)
        )
        r = stub.SendMdiCommand(
            linuxcnc_pb2.SendMdiCommandRequest(command="G8")
        )
        _assert(r.result == common_pb2.COMMAND_RESULT_DONE, f"MDI G8 failed: {r}")
        r = stub.SendMdiCommand(
            linuxcnc_pb2.SendMdiCommandRequest(command="G53 G0 X0.5 Z-0.5")
        )
        _assert(r.result == common_pb2.COMMAND_RESULT_DONE, f"MDI failed: {r}")
        _wait_for(
            lambda: (
                abs(
                    stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest())
                    .motion_status.trajectory_status.actual_position.x
                    - 0.5
                )
                < 0.02
                and abs(
                    stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest())
                    .motion_status.trajectory_status.actual_position.z
                    + 0.5
                )
                < 0.02
            ),
            desc="MDI target position (X=0.5, Z=-0.5)",
        )
        pos = stub.ReadStatus(
            linuxcnc_pb2.ReadStatusRequest()
        ).motion_status.trajectory_status.actual_position
        print(f"      Reached actual_position: X={pos.x:.3f}, Z={pos.z:.3f}")

        stub.SetFlood(linuxcnc_pb2.SetFloodRequest(enabled=True))
        stub.SetMist(linuxcnc_pb2.SetMistRequest(enabled=True))
        stub.SetFeedOverride(linuxcnc_pb2.SetFeedOverrideRequest(rate=1.1))
        stub.SetRapidOverride(linuxcnc_pb2.SetRapidOverrideRequest(rate=0.5))
        stub.SetOptionalStop(linuxcnc_pb2.SetOptionalStopRequest(enabled=True))
        stub.SetBlockDelete(linuxcnc_pb2.SetBlockDeleteRequest(enabled=True))
        stub.LoadToolTable(linuxcnc_pb2.LoadToolTableRequest())
        stub.SetSpindle(
            linuxcnc_pb2.SetSpindleRequest(
                direction=motion_pb2.SPINDLE_DIRECTION_FORWARD,
                speed=600.0,
                spindle=0,
            )
        )

        status = stub.ReadStatus(linuxcnc_pb2.ReadStatusRequest())
        _assert(status.io_status.coolant_status.flood, "flood should be on")
        _assert(status.io_status.coolant_status.mist, "mist should be on")
        _assert(
            abs(status.motion_status.trajectory_status.feed_scale - 1.1) < 0.01,
            "feed_scale should be 1.1",
        )
        _assert(
            abs(status.motion_status.trajectory_status.rapid_scale - 0.5) < 0.01,
            "rapid_scale should be 0.5",
        )
        _assert(status.task_status.optional_stop_enabled, "optional_stop should be True")
        _assert(status.task_status.block_delete_enabled, "block_delete should be True")
        _assert(
            status.motion_status.spindle_status[0].direction
            == motion_pb2.SPINDLE_DIRECTION_FORWARD,
            "spindle should be FORWARD",
        )

        stub.SetSpindle(
            linuxcnc_pb2.SetSpindleRequest(
                direction=motion_pb2.SPINDLE_DIRECTION_STOPPED, spindle=0
            )
        )
        stub.SetFlood(linuxcnc_pb2.SetFloodRequest(enabled=False))
        stub.SetMist(linuxcnc_pb2.SetMistRequest(enabled=False))

        # 8. StreamErrors (trigger an intentional invalid MDI G-code error)
        print("[8/9] Testing StreamErrors with intentional invalid MDI...")
        err_stream = stub.StreamErrors(linuxcnc_pb2.StreamErrorsRequest())
        received_errors: list[message_pb2.SystemMessage] = []

        def _consume_err() -> None:
            try:
                for msg in err_stream:
                    received_errors.append(msg)
                    err_stream.cancel()
                    break
            except grpc.RpcError:
                pass

        err_thread = threading.Thread(target=_consume_err, daemon=True)
        err_thread.start()
        time.sleep(0.15)
        stub.SendMdiCommand(
            linuxcnc_pb2.SendMdiCommandRequest(command="G999")
        )
        err_thread.join(timeout=5.0)
        _assert(len(received_errors) == 1, "expected 1 streamed error message")
        print(
            f"      Received streamed error: type={received_errors[0].type}, "
            f"message={received_errors[0].message!r}"
        )

        # 9. HAL component + pin lifecycle + system HAL pin read
        print("[9/9] Testing HAL component/pin lifecycle and system pin read...")
        comp = stub.CreateComponent(
            linuxcnc_pb2.CreateComponentRequest(name="grpc_live_smoke")
        )
        _assert(comp.name == "grpc_live_smoke" and not comp.ready, "comp created")

        pin = stub.CreatePin(
            linuxcnc_pb2.CreatePinRequest(
                component_name="grpc_live_smoke",
                name="speed-cmd",
                type=pin_pb2.HAL_PIN_TYPE_FLOAT,
                dir=pin_pb2.HAL_PIN_DIR_OUT,
                initial_value=pin_pb2.HalPinValue(float_value=42.5),
            )
        )
        _assert(abs(pin.value.float_value - 42.5) < 1e-6, "initial pin value")

        ready = stub.ReadyComponent(
            linuxcnc_pb2.ReadyComponentRequest(name="grpc_live_smoke")
        )
        _assert(ready.ready, "comp should be ready")

        stub.SetPinValue(
            linuxcnc_pb2.SetPinValueRequest(
                pin_name="grpc_live_smoke.speed-cmd",
                value=pin_pb2.HalPinValue(float_value=99.25),
            )
        )
        got = stub.GetPinValue(
            linuxcnc_pb2.GetPinValueRequest(pin_name="grpc_live_smoke.speed-cmd")
        )
        _assert(abs(got.value.float_value - 99.25) < 1e-6, "updated pin value")

        sys_pin = stub.GetPinValue(
            linuxcnc_pb2.GetPinValueRequest(pin_name="iocontrol.0.emc-enable-in")
        )
        print(f"      System pin iocontrol.0.emc-enable-in = {sys_pin.value.bit_value}")
        _assert(sys_pin.value.bit_value is True, "iocontrol.0.emc-enable-in should be True")

        stub.DeleteComponent(
            linuxcnc_pb2.DeleteComponentRequest(name="grpc_live_smoke")
        )

        # Safety check: unset enum rejected
        try:
            stub.SetAuto(linuxcnc_pb2.SetAutoRequest())
            raise AssertionError("SetAuto with UNSPECIFIED should fail")
        except grpc.RpcError as exc:
            _assert(
                exc.code() == grpc.StatusCode.INVALID_ARGUMENT,
                f"expected INVALID_ARGUMENT, got {exc.code()}",
            )

        print("ALL 9 LIVE LINUXCNC SMOKE CHECKS PASSED!")
    finally:
        channel.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Live LinuxCNC gRPC smoke client")
    parser.add_argument("--target", default="127.0.0.1:50051")
    args = parser.parse_args()
    run_smoke_test(args.target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
