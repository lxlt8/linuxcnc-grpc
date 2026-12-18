"""CLI entrypoint and gRPC server factory for the LinuxCNC Python server."""

from __future__ import annotations

import argparse
from concurrent import futures
from dataclasses import dataclass
import logging
import signal
import sys
import threading
from typing import Any, Sequence

import grpc

from proto.linuxcnc import linuxcnc_pb2_grpc
from python.backend.fake_backend import FakeBackend
from python.backend.interfaces import LinuxCncBackendProtocol
from python.backend.linuxcnc_backend import LinuxCncBackend
from python.hal.hal_handler import HalHandler
from python.preview.gcode_previewer import GCodePreviewer
from python.reader.error_reader import ErrorBroadcaster, ErrorReader
from python.reader.status_reader import StatusReader
from python.service import LinuxCncServicer
from python.writer.command_writer import CommandWriter

logger = logging.getLogger(__name__)


@dataclass
class ServerHandle:
    """Running or bound gRPC server bundle with clean shutdown helper."""

    server: grpc.Server
    hal_handler: HalHandler
    error_broadcaster: ErrorBroadcaster
    stop_event: threading.Event
    port: int

    def stop(self, grace: float = 5.0) -> None:
        self.stop_event.set()
        self.error_broadcaster.shutdown()
        self.server.stop(grace=grace).wait()
        self.hal_handler.shutdown()


def create_server(
    backend: LinuxCncBackendProtocol,
    host: str = "0.0.0.0",
    port: int = 50051,
    max_workers: int = 10,
    command_timeout: float = 5.0,
    error_poll_interval_s: float = 0.05,
    gcode_module: Any | None = None,
) -> ServerHandle:
    """Build and bind a gRPC server backed by `backend` without starting it."""
    constants = backend.constants
    stop_event = threading.Event()
    status_reader = StatusReader(backend.stat, constants)
    error_reader = ErrorReader(backend.error, constants)
    error_broadcaster = ErrorBroadcaster(
        error_reader, poll_interval_s=error_poll_interval_s
    )
    command_writer = CommandWriter(
        backend.command, constants, command_timeout=command_timeout
    )
    hal_handler = HalHandler(backend.hal, constants)
    gcode_previewer = GCodePreviewer(
        ini_channel=backend.ini,
        stat_channel=backend.stat,
        gcode_module=gcode_module,
    )

    servicer = LinuxCncServicer(
        status_reader=status_reader,
        error_reader=error_reader,
        error_broadcaster=error_broadcaster,
        ini_channel=backend.ini,
        command_writer=command_writer,
        hal_handler=hal_handler,
        gcode_previewer=gcode_previewer,
        stop_event=stop_event,
    )

    server = grpc.server(futures.ThreadPoolExecutor(max_workers=max_workers))
    linuxcnc_pb2_grpc.add_LinuxCncServicer_to_server(servicer, server)
    bound_port = server.add_insecure_port(f"{host}:{port}")
    if bound_port == 0:
        raise RuntimeError(f"Failed to bind gRPC server on {host}:{port}")

    return ServerHandle(
        server=server,
        hal_handler=hal_handler,
        error_broadcaster=error_broadcaster,
        stop_event=stop_event,
        port=bound_port,
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LinuxCNC gRPC server (Python API backend)."
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Interface/host to bind (default: 0.0.0.0).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=50051,
        help="TCP port to listen on (default: 50051).",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=10,
        help="Maximum gRPC ThreadPoolExecutor workers (default: 10).",
    )
    parser.add_argument(
        "--command-timeout",
        type=float,
        default=5.0,
        help="Timeout in seconds for command.wait_complete() (default: 5.0).",
    )
    parser.add_argument(
        "--linuxcnc-python-path",
        default=None,
        help=(
            "Optional path containing LinuxCNC's Python modules "
            "(e.g. /home/dragos/Apps/linuxcnc/lib/python or "
            "/usr/lib/python3/dist-packages). Also reads LINUXCNC_PYTHON_PATH."
        ),
    )
    parser.add_argument(
        "--ini-file",
        default=None,
        help=(
            "Optional LinuxCNC INI file path for GetIniValue RPCs "
            "(defaults to stat.ini_filename or INI_FILE_NAME env var)."
        ),
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run against an in-memory FakeBackend instead of live LinuxCNC.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="Logging verbosity (default: INFO).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    backend: LinuxCncBackendProtocol
    if args.mock:
        logger.info("Starting LinuxCNC gRPC server with FakeBackend (--mock).")
        backend = FakeBackend()
    else:
        backend = LinuxCncBackend(
            linuxcnc_python_path=args.linuxcnc_python_path,
            ini_file=args.ini_file,
        )

    handle = create_server(
        backend=backend,
        host=args.host,
        port=args.port,
        max_workers=args.max_workers,
        command_timeout=args.command_timeout,
    )

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received signal %s; shutting down gRPC server...", signum)
        handle.stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    handle.server.start()
    logger.info("LinuxCNC gRPC server listening on %s:%d", args.host, handle.port)

    try:
        while not handle.stop_event.wait(timeout=0.5):
            pass
    finally:
        logger.info("Stopping gRPC server...")
        handle.stop(grace=5.0)
        backend.close()
        logger.info("Shutdown complete.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
