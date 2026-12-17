# LinuxCNC gRPC Server — Python Implementation Plan (`python/`)

## 1. Goal & Motivation

Replace the C++ gRPC server in `cpp/` with a Bazel-built Python gRPC server in `python/`.

- **Why Python:** LinuxCNC's internal C++ NML/EMC headers and shared libraries (`emc_nml.hh`, `cmd_msg.hh`, `stat_msg.hh`, `libnml`) are internal implementation details whose ABI and headers shift across releases. By contrast, LinuxCNC's official `linuxcnc` and `hal` Python modules are the documented, stable user-space API used by official UIs (AXIS, QtVCP, Gmoccapy, etc.).
- **Migration posture:** Keep `cpp/` untouched as a behavioral reference until the Python server achieves feature parity and is validated against a live LinuxCNC simulation. Once verified, update the root `BUILD.bazel` alias (`//:server`) and `README.md`.

---

## 2. Repository & Build Context

Current baseline on `main`:

- **Bazel:** `9.3.3` (pinned in `.bazeliskrc`), **Bzlmod** (`MODULE.bazel`, no `WORKSPACE`).
- **Bzlmod dependencies (`MODULE.bazel`):**
  - `protobuf` `37.0`
  - `grpc` `1.86.0` (Python runtime via `pip.parse` with `grpcio==1.86.0`)
  - `rules_cc` `0.2.30`
  - `rules_foreign_cc` `0.17.0`
  - `rules_python` `2.5.2`
  - `linuxcnc` (lazy `new_local_repository` -> `/home/dragos/Apps/linuxcnc`, used only by `cpp/`)
  - `linuxcnc_proto` `0.1.0` (`local_path_override` -> `/home/dragos/IdeaProjects/linuxcnc-proto`, providing native `linuxcnc_py_proto` / `linuxcnc_py_grpc` targets with Kotlin targets isolated under `//proto/linuxcnc/kt`)
- **C++ reference targets:**
  - `//cpp:server` (`cpp/linuxcnc_server.cc`)
  - `//cpp/reader:status_reader`, `//cpp/reader:error_reader`
  - `//cpp/writer:command_writer`
  - `//cpp:hal_handler`, `//cpp:component`
- **IDE config:** `.bazelproject` (currently lists `cpp` and `third_party`; will need `python` added and `python` uncommented under `additional_languages`).

---

## 3. Target Directory & Package Layout

Mirror the modular structure of `cpp/` while introducing a clean backend abstraction for hermetic testing:

```text
python/
├── AGENTS.md                       # This implementation plan & agent instructions
├── BUILD.bazel                     # py_library(:service), py_binary(:server)
├── server.py                       # CLI entrypoint, server bootstrap, signal handling
├── service.py                      # LinuxCncServicer implementing the gRPC service
├── proto/
│   └── BUILD.bazel                 # py_proto_library & py_grpc_library wrappers (if hosted here)
├── backend/
│   ├── BUILD.bazel
│   ├── interfaces.py               # Protocol/ABC definitions for Stat, Command, Error, and HAL
│   ├── linuxcnc_backend.py         # Real adapter wrapping `import linuxcnc` and `import hal`
│   └── fake_backend.py             # In-memory fake backend for hermetic tests & --mock mode
├── reader/
│   ├── BUILD.bazel
│   ├── status_reader.py            # Maps linuxcnc.stat -> CncStatus proto
│   └── error_reader.py             # Polls linuxcnc.error_channel -> SystemMessage proto
├── writer/
│   ├── BUILD.bazel
│   └── command_writer.py           # Translates gRPC requests -> linuxcnc.command + wait_complete()
├── hal/
│   ├── BUILD.bazel
│   └── hal_handler.py              # Manages HAL components and pins via `hal`
└── tests/
    ├── BUILD.bazel
    ├── test_status_reader.py
    ├── test_error_reader.py
    ├── test_command_writer.py
    ├── test_hal_handler.py
    └── test_server_integration.py  # Real gRPC server/client round-trip with FakeBackend
```

---

## 4. Bazel, Protobuf & Runtime Strategy

### 4.1 Bzlmod Python Setup (`MODULE.bazel`)

1. Add `bazel_dep(name = "rules_python", version = "...")` aligned with `grpc` `1.86.0` and `protobuf` `37.0` (run `bazel mod graph` first to inspect versions already pulled in transitively).
2. Configure two complementary execution modes so development/CI tests are hermetic while live LinuxCNC runs match the native CPython ABI of `linuxcnc` and `hal`:
   - **Hermetic default (for `bazel test //python/...` and CI):** Register a hermetic `rules_python` toolchain via `python.toolchain(python_version = "<3.x>", is_default = True)` matching the target LinuxCNC Python minor version (e.g., Debian 12 Bookworm = `3.11`, Debian 13 Trixie = `3.13`, or local RIP Python version).
   - **System / local Python runtime (for running against live LinuxCNC):** Provide a `local_runtime_repo` + `local_runtime_toolchains_repo` configuration (or `.bazelrc` `--config=system_python` flag) so `bazel run --config=system_python //python:server` executes with the host Python interpreter that matches the compiled `linuxcnc*.so` and `_hal*.so` C extensions.
3. **Python package dependencies (`grpcio`, `protobuf`, `pytest`/etc.):**
   - Prefer using `@grpc` / `@protobuf` Bazel targets where provided by `py_grpc_library` and `py_proto_library`.
   - If additional PyPI packages are needed (or when running under `--config=system_python`), declare a locked `requirements.txt` via `rules_python`'s `pip.parse` extension with versions matching `protobuf 37.0` and `grpc 1.86.0`.

### 4.2 Protobuf & gRPC Stub Generation

- First inspect `/home/dragos/IdeaProjects/linuxcnc-proto` to confirm exact `proto_library` labels, package paths, and whether Python targets already exist there.
- **Primary plan (wrapper targets in `python/proto/BUILD.bazel`):**
  - Load `py_proto_library` from `@protobuf//bazel:py_proto_library.bzl` and `py_grpc_library` from `@grpc//bazel:python_rules.bzl`.
  - Wrap `@linuxcnc_proto//proto/linuxcnc:...` `proto_library` targets into `linuxcnc_py_proto` (plus transitive status/message/hal `py_proto_library` targets as needed) and `linuxcnc_py_grpc`.
  - Verify generated import paths match the proto layout (e.g., `from proto.linuxcnc import linuxcnc_pb2, linuxcnc_pb2_grpc`).
- **Alternative:** If `linuxcnc-proto` is updated directly to own `py_proto_library` / `py_grpc_library` alongside its existing `cc_proto_library` / `cc_grpc_library` targets, `python/` can depend on `@linuxcnc_proto//proto/linuxcnc:linuxcnc_py_grpc` directly and omit `python/proto/BUILD.bazel`.

### 4.3 Providing `linuxcnc` & `hal` Modules at Runtime

Because `linuxcnc` and `hal` are compiled CPython extension modules distributed with LinuxCNC (not on PyPI), support **both** installation styles without breaking hermetic Bazel tests:

1. **Debian/apt system-installed LinuxCNC (`linuxcnc-uspace` / `python3-linuxcnc`):**
   - Modules reside in `/usr/lib/python3/dist-packages/`.
   - Works out of the box under `--config=system_python` (or when that site-packages path is added via `--linuxcnc-python-path` / `PYTHONPATH` with a matching CPython ABI).
2. **Local Run-In-Place (RIP) build (`/home/dragos/Apps/linuxcnc`):**
   - Modules reside in `/home/dragos/Apps/linuxcnc/lib/python` (typically exposed by sourcing `scripts/rip-environment`, which sets `PYTHONPATH`, `LD_LIBRARY_PATH`, and `LINUXCNC_HOME`).
   - `server.py` should also support an explicit `--linuxcnc-python-path` flag / `LINUXCNC_PYTHON_PATH` environment variable (prepended to `sys.path` before lazy-importing `linuxcnc` and `hal`).
3. **Hermetic testing & dry-run (`FakeBackend`):**
   - `import linuxcnc` and `import hal` must ONLY occur lazily inside `python/backend/linuxcnc_backend.py`.
   - All unit and integration tests run against `FakeBackend` with zero dependency on a local LinuxCNC installation.

---

## 5. Service & API Mapping (`cpp/` -> Python)

Before writing code, inspect `/home/dragos/IdeaProjects/linuxcnc-proto` for the authoritative list of RPCs, message schemas, and enum values. Below is the complete mapping derived from the current `cpp/` implementation, including known C++ bugs to fix and Python API gaps to handle explicitly.

### 5.1 Status & Error Readers

| RPC | C++ Reference | Python API (`linuxcnc`) | Notes & Bug Fixes |
| --- | --- | --- | --- |
| `ReadStatus` | `cpp/reader/status_reader.cc` | `stat.poll()` -> read `stat` attributes | Populate `TaskStatus`, `IoStatus`, `MotionStatus`. **Fix C++ bugs:** (1) `feed_override_enabled` must read `stat.feed_override_enabled` (C++ mistakenly copied `feed_hold_enabled`); (2) `tool_from_pocket` must read the actual tool/pocket attribute rather than duplicating `tool_in_spindle`; (3) replace C++'s fragile `enum - 1` casts with explicit `dict` maps for `TaskMode`, `TaskState`, `TaskExecState`, `InterpreterState`, `TrajectoryMode`, `LengthUnit`, and `SpindleDirection`. |
| `ReadError` | `cpp/reader/error_reader.cc` | `error_channel.poll()` | Returns `(kind, text)` or `None`. **Fix C++ bug:** C++ passed a stack `std::string*` to `set_allocated_message` (UB); Python sets `msg.message = text`. Map `OPERATOR_ERROR`, `OPERATOR_TEXT`, `OPERATOR_DISPLAY`, `NML_ERROR`, `NML_TEXT`, `NML_DISPLAY` explicitly and set `timestamp_millis = int(time.time() * 1000)`. Define clear gRPC behavior when queue is empty (verify client expectation: e.g., `StatusCode.NOT_FOUND` vs empty response). Note that `error_channel.poll()` is destructive—only one process should drain the LinuxCNC error queue. |

**Status attribute verification checklist** (verify against `dir(linuxcnc.stat())` on the target LinuxCNC version):
- **Task:** `task_mode`, `task_state`, `exec_state`, `interp_state`, `call_level`, `motion_line`, `current_line`, `read_line`, `optional_stop`, `block_delete`, `input_timeout`, `file`, `command`, `g5x_offset`, `g5x_index`, `g92_offset`, `rotation_xy`, `tool_offset`, `gcodes`, `mcodes`, `settings`, `program_units`, `interpreter_errcode`, `task_paused`, `delay_left`, `queued_mdi_commands`.
- **I/O:** `pocket_prepped`, `tool_in_spindle`, `tool_from_pocket` (verify availability in target LinuxCNC 2.9+), `mist`, `flood`, `estop`, `lube`, `lube_level`. Check whether `IoStatus.cycle_time`, `reason`, `fault` exist on `linuxcnc.stat` or default cleanly.
- **Trajectory:** `linear_units`, `angular_units`, `cycle_time`, `joints`, `spindles`, `axis_mask`, `motion_mode`, `enabled`, `inpos`, `queue`, `active_queue`, `queue_full`, `id`, `paused`, `feedrate` (`scale`), `rapidrate` (`rapid_scale`), `position`, `actual_position`, `velocity`, `acceleration`, `max_velocity`, `max_acceleration`, `probed_position`, `probe_tripped`, `probing`, `probe_val`, `kinematics_type`, `motion_type`, `distance_to_go`, `dtg`, `current_vel`, `feed_override_enabled`, `adaptive_feed_enabled`, `feed_hold_enabled`.
- **Joint / Axis / Spindle & Motion:** `joint` (tuple of dicts), `axis` (tuple of dicts), `spindle` (tuple of dicts), `din` (`synch_di`), `dout` (`synch_do`), `ain` (`analog_input`), `aout` (`analog_output`), `debug`, `on_soft_limit` (if exposed), `external_offsets_applied` (if exposed), `eoffset_pose` (if exposed), `num_extrajoints` (if exposed), `jogging_active` (if exposed), `misc_error` (if exposed). Document any field not exposed by `linuxcnc.stat` and default safely without raising `AttributeError`.
- **Position helper:** Map 9-tuple `(x, y, z, a, b, c, u, v, w)` to `Position` fields (`r = 0.0` unless proto defines otherwise).

### 5.2 Command Writer

All command methods execute under a dedicated command lock and call `command.wait_complete(timeout)` (default `5.0`s, configurable), returning the completion status in `SendCommandResponse.result`.

| RPC | Python API (`linuxcnc.command`) | Notes & Bug Fixes |
| --- | --- | --- |
| `SetTaskMode` | `cmd.mode(MODE_MAP[req.task_mode])` | Use explicit map (`MODE_MANUAL`, `MODE_AUTO`, `MODE_MDI`). |
| `SetTaskState` | `cmd.state(STATE_MAP[req.task_state])` | **Fix C++ bug:** C++ had an off-by-one mismatch between `status_reader` (`state - 1`) and `command_writer` (no `+ 1`). Explicit map fixes this. |
| `TaskAbort` | `cmd.abort()` | |
| `HomeAxis` | `cmd.home(req.joint_number)` | Note `-1` homes all joints in LinuxCNC. |
| `UnhomeAxis` | `cmd.unhome(req.joint_number)` | |
| `OverrideLimits` | `cmd.override_limits()` | **API difference:** `linuxcnc.command.override_limits()` takes no joint parameter (overrides all limits until next jog). Log/ignore `joint_number` or verify proto intent. |
| `SetMotionMode` | `cmd.teleop_enable(0 \| 1)` | Maps `MotionMode.JOINT` -> `0`, `MotionMode.TELEOP` -> `1`. (Present in `linuxcnc-proto`, newly implemented in Python.) |
| `JogContinuous` | `cmd.jog(JOG_CONTINUOUS, bool(req.jog_mode), req.joint_or_axis, req.velocity)` | Verify `jog_mode` bool semantics (`True` = joint jog, `False` = teleop axis jog) against `linuxcnc-proto`. |
| `JogIncremental` | `cmd.jog(JOG_INCREMENT, bool(req.jog_mode), req.joint_or_axis, req.velocity, req.stepsize)` | |
| `JogAbsolute` | **API Gap** | Standard `linuxcnc.command.jog()` exposes `JOG_STOP`, `JOG_CONTINUOUS`, `JOG_INCREMENT`—not `JOG_ABS`. Verify target LinuxCNC build; if unsupported, return `StatusCode.UNIMPLEMENTED` with a clear explanation (do not silently return `0`). |
| `JogStop` | `cmd.jog(JOG_STOP, bool(req.jog_mode), req.joint_or_axis)` | **Fix C++ bug:** C++ accidentally sent `EMC_JOG_ABS` instead of stop. |
| `SetMinPositionLimit` | `cmd.set_min_limit(req.joint_num, req.limit)` | |
| `SetMaxPositionLimit` | `cmd.set_max_limit(req.joint_num, req.limit)` | |
| `SetBacklash` | **API Gap** | Standard `linuxcnc.command` does not expose `set_backlash`. Verify target LinuxCNC build; if unsupported, return `StatusCode.UNIMPLEMENTED` cleanly (or document INI/HAL alternative). |
| `SetFeedHold` | `cmd.set_feed_hold(int(req.mode))` | |
| `LoadTaskPlan` | `cmd.reset_interpreter()` (if needed) + `cmd.program_open(req.file_name)` | Verify whether `reset_interpreter()` is needed before `program_open()`. |
| `LoadToolTable` | `cmd.load_tool_table()` | Newly implemented (was `// todo` in C++). |
| `SendMdiCommand` | `cmd.mdi(req.command)` | |
| `SetAuto` | `cmd.auto(AUTO_MAP[...], ...)` | Newly implemented (was `// todo` in C++). Inspect `SetAutoRequest` fields in `linuxcnc-proto` (`AUTO_RUN`, `AUTO_PAUSE`, `AUTO_RESUME`, `AUTO_STEP`, start line). |
| `SetBlockDelete` | `cmd.set_block_delete(bool(req.enabled))` | |
| `SetFeedOverride` | `cmd.feedrate(req.rate)` | Verify whether a separate enable/disable RPC (`set_feed_override`) exists in `linuxcnc-proto`. |
| `SetFlood` | `cmd.flood(FLOOD_ON if req.enabled else FLOOD_OFF)` | |
| `SetMist` | `cmd.mist(MIST_ON if req.enabled else MIST_OFF)` | |
| `SetOptionalStop` | `cmd.set_optional_stop(bool(req.stop))` | |
| `SetRapidOverride` | `cmd.rapidrate(req.rate)` | |
| `SetSpindle` | `cmd.spindle(direction, req.speed, spindle_idx)` | Map `enabled` + `direction` to `SPINDLE_FORWARD` / `SPINDLE_REVERSE` / `SPINDLE_OFF`; support multi-spindle index if present in proto (default `0`). |
| `SetSpindleOverride` | `cmd.spindleoverride(req.rate, spindle_idx)` | Support multi-spindle index if present in proto (default `0`). |

> **Also check `linuxcnc-proto` for additional RPCs** not yet present in `cpp/linuxcnc_server.cc` (e.g., streaming status/errors, pin read/write, teleop mode, spindle brake, digital/analog outputs, INI queries) and include them in the implementation once inspected.

### 5.3 HAL Handler (`hal/hal_handler.py`)

| RPC | Python API (`hal`) | Notes |
| --- | --- | --- |
| `GetComponents` | Track managed components (+ check `hal.component_exists` / HAL introspection if proto expects all system components) | Clarify from `linuxcnc-proto` whether this lists only server-created components (as in C++) or all HAL components. |
| `CreateComponent` | `hal.component(name)` | Return `StatusCode.ALREADY_EXISTS` if already registered; store component wrapper in thread-safe registry. |
| `GetPins` | Return pins tracked on the requested component (or inspect via HAL helpers) | Newly implemented (was `// todo` in C++). |
| `CreatePin` | `comp.newpin(name, hal_type, hal_dir)` | Newly implemented (was a hardcoded stub in C++). Map `HalPinType` (`BIT`, `FLOAT`, `S32`, `U32`) and `HalPinDir` (`IN`, `OUT`, `IO`) explicitly. |

**Important LinuxCNC HAL lifecycle constraints:**
- `comp.newpin(...)` can ONLY be called **before** `comp.ready()`. Once `ready()` is called, HAL locks pin creation on that component.
- Check `linuxcnc-proto` to see if there is a `ReadyComponent` / `SetComponentReady` RPC or whether components remain unready until finalized. Document and enforce clear `FAILED_PRECONDITION` errors if `CreatePin` is called after `ready()`.
- On server shutdown, call `comp.exit()` on every managed component so HAL cleans up userspace components gracefully instead of leaving stale entries.

---

## 6. Concurrency, Error Handling & Observability

- **Thread safety:** `grpc.server(futures.ThreadPoolExecutor(...))` dispatches RPCs concurrently, while LinuxCNC's NML (`stat`, `command`, `error_channel`) and `hal` C extensions are not thread-safe. Guard each subsystem with its own `threading.Lock`:
  - `_stat_lock` for `stat.poll()` + snapshot read (keeps status polling fast even while a command blocks in `wait_complete()`).
  - `_cmd_lock` for `command.*()` + `wait_complete()`.
  - `_error_lock` for `error_channel.poll()`.
  - `_hal_lock` for component/pin registry and `hal` mutations.
- **gRPC status code mapping:**
  - `INVALID_ARGUMENT` — unknown enum value, missing required field, out-of-range index.
  - `ALREADY_EXISTS` — duplicate HAL component or pin.
  - `NOT_FOUND` — unknown HAL component/pin (and empty error queue if chosen).
  - `FAILED_PRECONDITION` — invalid machine/HAL state (e.g., `CreatePin` after `ready()`, invalid mode for command).
  - `UNIMPLEMENTED` — RPC with no safe equivalent in LinuxCNC Python API (e.g., `JogAbsolute`, `SetBacklash` if absent).
  - `DEADLINE_EXCEEDED` — `command.wait_complete()` timed out.
  - `UNAVAILABLE` — LinuxCNC not running / NML channel disconnected (`linuxcnc.error`).
  - `INTERNAL` — unexpected exceptions (logged with stack trace).
- **Logging & CLI (`server.py`):**
  - Use Python `logging` (never bare `print`).
  - Flags: `--host` (default `0.0.0.0`), `--port` (default `50051`), `--max-workers` (default `10`), `--command-timeout` (default `5.0`), `--linuxcnc-python-path` (optional), `--mock` (run with `FakeBackend`), `--log-level` (default `INFO`).
  - Handle `SIGINT` and `SIGTERM` cleanly: stop gRPC server with grace period, then exit all managed HAL components.

---

## 7. Phased Implementation Roadmap

### Phase 0 — Proto & Target Environment Audit
- [x] Audited `dragossusi/linuxcnc-proto` against LinuxCNC `2.9.10` (`emcmodule.cc`, `halmodule.cc`, `hal.py`, `canon.hh`) and cleaned up `linuxcnc-proto` (`0.1.0`) to 7 cohesive `.proto` files (48 RPCs total): all `snake_case` fields, `*_UNSPECIFIED = 0` command/status enums, `JointType` enum, non-negative `SpindleDirection`, `ToolEntry` tool table, `StreamStatus`/`StreamErrors`, `GetIniValue`, full HAL lifecycle + `HalPinValue` `oneof` + system pin access, and complete `linuxcnc.command` coverage (removing unsupported `JogAbsolute`/`SetBacklash`).

### Phase 1 — Bazel / Bzlmod Scaffolding & Proto Targets
- [x] Added `rules_python 2.5.2` + `pip.parse` (`grpcio==1.86.0`) to `MODULE.bazel` and `linuxcnc-proto/MODULE.bazel` aligned with Bazel `9.3.3`, `protobuf 37.0`, and `grpc 1.86.0`.
- [x] Configured hermetic Python `3.13` toolchain (default) and optional `--config=system_python` runtime env toolchain in `MODULE.bazel` / `.bazelrc`.
- [x] Exposed native `py_proto_library` / `py_grpc_library` targets directly from `@linuxcnc_proto` (isolated from `//proto/linuxcnc/kt`) and aliased them in `python/proto/BUILD.bazel`.
- [x] Updated `.bazelproject` to include `python` and enable Python language support.
- [x] **Verify:** `bazelisk test //python/proto:proto_smoke_test` passes.

### Phase 2 — Backend Abstraction (`python/backend/`)
- [x] Create `interfaces.py` defining typed `Protocol`s, `StatSnapshot`, `LinuxCncConstants`, and domain exceptions.
- [x] Create `linuxcnc_backend.py` wrapping `linuxcnc` and `hal` with lazy imports, optional `LINUXCNC_PYTHON_PATH` injection, per-channel locks, and connection health checks.
- [x] Create `fake_backend.py` with realistic defaults and state transitions for hermetic testing and `--mock` mode.
- [x] **Verify:** `bazelisk test //python/backend:backend_test` passes without LinuxCNC installed.

### Phase 3 — Status & Error Readers (`python/reader/`)
- [x] Implement `status_reader.py` covering `TaskStatus`, `IoStatus`, `MotionStatus` (trajectory, joints, axes, spindles, I/O arrays) with explicit enum maps and safe attribute access.
- [x] Implement `error_reader.py` with explicit `MessageType` mapping, epoch ms timestamps, and `NotFoundError` empty-queue handling.
- [x] Write thorough unit tests in `python/tests/test_status_reader.py` and `python/tests/test_error_reader.py` (including regression tests for the C++ bugs fixed in Section 5.1).
- [x] **Verify:** `bazelisk test //python/tests:test_status_reader //python/tests:test_error_reader`.

### Phase 4 — Command Writer (`python/writer/`)
- [x] Implemented `command_writer.py` for all 34 command RPCs in `LinuxCnc` (including `ResetInterpreter`, `SetMotionMode`, `SetFeedOverrideEnable`, `SetMaxVelocity`, `SetAdaptiveFeed`, `SetSpindleOverrideEnable`, `SetSpindleBrake`, `SetToolOffset`, `SetDigitalOutput`, `SetAnalogOutput`, `LoadToolTable`, `SetAuto`, `JogStop`), rejecting unset `*_UNSPECIFIED = 0` enums and returning typed `CommandResult`.
- [x] Wrote unit tests in `python/tests/test_command_writer.py` covering every RPC, safety enum rejections, timeouts, and error results.
- [x] **Verify:** `bazelisk test //python/tests:test_command_writer`.

### Phase 5 — HAL Handler (`python/hal/`)
- [x] Implemented `hal_handler.py` (`GetComponents`, `CreateComponent`, `ReadyComponent`, `UnreadyComponent`, `DeleteComponent`, `GetPins`, `CreatePin`, `GetPinValue`, `SetPinValue` for managed & system pins) plus shutdown cleanup (`exit()`).
- [x] Wrote unit tests in `python/tests/test_hal_handler.py` covering duplicates, invalid types/dirs, oneof mismatches, `ready()`/`unready()` lifecycle, system pins, and deletion.
- [x] **Verify:** `bazelisk test //python/tests:test_hal_handler`.

### Phase 6 — gRPC Service, Server Entrypoint & Integration Tests
- [x] Implemented `python/service.py` (`LinuxCncServicer`) wiring all 48 RPCs including `StreamStatus`, `StreamErrors` (`ErrorBroadcaster`), and `GetIniValue`, with standardized gRPC error mapping.
- [x] Implemented `python/server.py` CLI (`--mock`, `--ini-file`, `--linuxcnc-python-path`), logging, and `SIGINT`/`SIGTERM` graceful shutdown waking active streams.
- [x] Implemented `python/tests/test_server_integration.py` launching a real gRPC server on an ephemeral port (`127.0.0.1:0`) with `FakeBackend` and exercising unary, streaming, INI, HAL, and concurrent RPCs via `LinuxCncStub`.
- [x] **Verify:** `bazelisk test //python/...` passes (7/7 tests) and `bazelisk run //python:server -- --help` succeeds.

### Phase 7 — Live LinuxCNC Validation & Cutover
- [x] Added multi-version Python toolchains & `pip.parse` (`3.11`..`3.14`, default `3.14` matching local RIP) plus `--config=py311..py314` and `--config=system_python` in `.bazelrc`.
- [x] Added internal HAL anchor component (`linuxcnc_grpc_<pid>`) in `python/backend/linuxcnc_backend.py` so `hal.component_exists`/`get_value`/`set_p` work reliably before client components exist.
- [x] Validated end-to-end against a live headless LinuxCNC `2.9.10` lathe simulation (`sim/axis/lathe.ini`, `DISPLAY = dummy`) with `//python/tests:live_smoke_client`: all 9 live checks passed (`ReadStatus`, `GetIniValue`, `StreamStatus`, E-stop/power-on, homing, teleop/jog, MDI move + overrides/coolant/spindle/tool-table, `StreamErrors`, HAL component/pin lifecycle + system pin read, and graceful `SIGINT` shutdown).
- [x] Switched root `BUILD.bazel` `//:server` alias to `//python:server` (retaining `//:cpp_server`) and documented setup/run instructions in `README.md`.

---

## 8. Agent Guidelines & Guardrails

1. **Proto schema is the source of truth:** Never infer proto field names, enum numbering, or RPC signatures solely from `cpp/`. Always inspect `/home/dragos/IdeaProjects/linuxcnc-proto` (or generated `*_pb2.py` / `*_pb2.pyi`) before coding.
2. **Keep tests 100% hermetic:** Never import `linuxcnc` or `hal` at module top level outside `python/backend/linuxcnc_backend.py`. Every `bazel test //python/...` target must pass on machines without LinuxCNC installed.
3. **Do not port C++ bugs:** Explicitly verify fixes for `feed_override_enabled`, `tool_from_pocket`, `TaskState` enum offset, `JogStop` sending `EMC_JOG_ABS`, and `ErrorReader` string ownership.
4. **Type annotations & clean error handling:** Use Python type hints throughout (`typing` / `Protocol`), map failures to accurate `grpc.StatusCode` values, and log errors via `logging`.
5. **Keep `cpp/` intact during migration:** Do not modify or delete `cpp/` files unless explicitly requested.
6. **Verify every phase with Bazel:** Run `bazel build //python/...` and `bazel test //python/...` at the end of each phase before moving to the next.
