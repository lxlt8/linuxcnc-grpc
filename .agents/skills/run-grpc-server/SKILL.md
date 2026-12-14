---
name: run-grpc-server
description: >-
  Use this skill when the user asks to start, run, configure, stop, or
  smoke-test the linuxcnc-grpc server (in --mock mode or against a live
  LinuxCNC Run-In-Place or Debian/apt installation).
---

# Running the LinuxCNC gRPC Server

The server target is `//:server` (alias for `//python:server`, entrypoint `python/server.py`).

## 1. Choose the Run Mode

### Mock mode (no LinuxCNC required)

Runs against the in-memory `FakeBackend` using Bazel's hermetic Python toolchain:

```bash
bazelisk run //:server -- --mock --host 0.0.0.0 --port 50051
```

### Live LinuxCNC — Run-In-Place (RIP) build

Use `--config=system_python` so the host Python interpreter ABI matches the compiled `linuxcnc` and `_hal` C extensions.

Build first, then launch inside `rip-environment` (recommended, sets `PYTHONPATH`, `LD_LIBRARY_PATH`, and `LINUXCNC_HOME`):

```bash
bazelisk build --config=system_python //:server
/home/dragos/Apps/linuxcnc/scripts/rip-environment \
  ./bazel-bin/python/server --host 0.0.0.0 --port 50051
```

Alternatively, pass the LinuxCNC Python module path directly:

```bash
bazelisk run --config=system_python //:server -- \
  --linuxcnc-python-path /home/dragos/Apps/linuxcnc/lib/python \
  --host 0.0.0.0 --port 50051
```

### Live LinuxCNC — Debian/apt system install

Pair `--config=system_python` with the Python minor config matching the host OS (`py311` for Debian 12, `py312` for Ubuntu 24.04, `py313` for Debian 13, `py314` for Arch/RIP):

```bash
bazelisk run --config=system_python --config=py311 //:server -- \
  --host 0.0.0.0 --port 50051
```

> **Note:** When running the server inside an agent session so it stays up for subsequent requests, launch it as a background daemon (`IsDaemon: true` in `run_command`). For live LinuxCNC, ensure a LinuxCNC instance (or simulation) is already running before invoking NML/HAL RPCs.

## 2. CLI Options

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--host` | `0.0.0.0` | Interface/address to bind |
| `--port` | `50051` | TCP port to listen on |
| `--max-workers` | `10` | gRPC `ThreadPoolExecutor` worker count |
| `--command-timeout` | `5.0` | Timeout (seconds) for `command.wait_complete()` |
| `--linuxcnc-python-path` | `None` | Path prepended to `sys.path` for `linuxcnc`/`hal` (also reads `LINUXCNC_PYTHON_PATH`) |
| `--ini-file` | `None` | LinuxCNC INI path for `GetIniValue` (defaults to `stat.ini_filename` or `INI_FILE_NAME`) |
| `--mock` | `False` | Use in-memory `FakeBackend` instead of live LinuxCNC |
| `--log-level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, or `ERROR` |

## 3. Verify the Server

1. Check the server output for the ready log line:
   ```text
   LinuxCNC gRPC server listening on <host>:<port>
   ```
2. Against a live LinuxCNC simulation, run the end-to-end smoke client:
   ```bash
   bazelisk run //python/tests:live_smoke_client -- --target 127.0.0.1:50051
   ```
3. For hermetic verification (without starting a standalone server):
   ```bash
   bazelisk test //python/...
   ```

## 4. Shutdown & Troubleshooting

- **Graceful shutdown:** Send `SIGINT` or `SIGTERM`. The server stops active streams, shuts down gRPC with a 5s grace period, and calls `exit()` on managed HAL components.
- **`ImportError` / ABI mismatch for `linuxcnc` or `hal`:** Ensure `--config=system_python` is set and either `scripts/rip-environment` is active or `--linuxcnc-python-path` points to the matching compiled modules.
- **`Failed to bind gRPC server on <host>:<port>`:** Another process is already using the port—stop it or pass a different `--port`.
