# linuxcnc-grpc

gRPC server for controlling and monitoring [LinuxCNC](https://linuxcnc.org/) over the network using LinuxCNC's stable `linuxcnc` and `hal` Python APIs, built with Bazel (Bzlmod).

## Requirements

- **Bazelisk / Bazel `9.3.3`** (pinned in `.bazeliskrc`)
- **[linuxcnc-proto](https://github.com/dragossusi/linuxcnc-proto)** (`v0.1.0`, configured via `local_path_override` in `MODULE.bazel`)
- **LinuxCNC `2.9+`** at runtime (either system-installed Debian `linuxcnc-uspace` / `python3-linuxcnc`, or a local Run-In-Place build such as `/home/dragos/Apps/linuxcnc`)

## Build & Test (Hermetic, No LinuxCNC Required)

All unit and loopback gRPC integration tests run hermetically against an in-memory `FakeBackend`:

```bash
bazelisk test //python/...
```

To select a specific hermetic Python minor version matching your target OS (`py311` for Debian 12, `py312` for Ubuntu 24.04, `py313` for Debian 13, `py314` default for Arch/RIP):

```bash
bazelisk test --config=py311 //python/...
```

## Running the Server

### Mock mode (no LinuxCNC required)

```bash
bazelisk run //:server -- --mock --port 50051
```

### Live LinuxCNC (Run-In-Place build)

Use `--config=system_python` so the server runs with the host Python interpreter whose ABI matches your compiled `linuxcnc.so` and `_hal.so`:

```bash
bazelisk build --config=system_python //:server
/home/dragos/Apps/linuxcnc/scripts/rip-environment \
  ./bazel-bin/python/server --host 0.0.0.0 --port 50051
```

Or pass the module path explicitly:

```bash
bazelisk run --config=system_python //:server -- \
  --linuxcnc-python-path /home/dragos/Apps/linuxcnc/lib/python \
  --host 0.0.0.0 --port 50051
```

### Live LinuxCNC (Debian/apt system install)

Pair `--config=system_python` with the matching Python minor config (e.g., `--config=py311` on Debian 12 Bookworm or `--config=py313` on Debian 13 Trixie):

```bash
bazelisk run --config=system_python --config=py311 //:server -- \
  --host 0.0.0.0 --port 50051
```

### Live Smoke Client

To validate a running server against a LinuxCNC simulation (status, INI, streaming status/errors, homing, jogging, MDI, coolant/spindle, and HAL components/pins):

```bash
bazelisk run //python/tests:live_smoke_client -- --target 127.0.0.1:50051
```

## CLI Options

- `--host` (default `0.0.0.0`) — Bind address
- `--port` (default `50051`) — Listen port
- `--max-workers` (default `10`) — gRPC thread pool size
- `--command-timeout` (default `5.0`) — Timeout (seconds) for `command.wait_complete()`
- `--linuxcnc-python-path` — Optional path prepended to `sys.path` (also honors `LINUXCNC_PYTHON_PATH`)
- `--ini-file` — Optional LinuxCNC INI path for `GetIniValue` (defaults to `stat.ini_filename` or `INI_FILE_NAME`)
- `--mock` — Use the in-memory `FakeBackend`
- `--log-level` — `DEBUG`, `INFO`, `WARNING`, or `ERROR`
