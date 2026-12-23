# CLAUDE.md — mini-bmc

Context for AI coding assistants (and humans) working in this repo.
Keep the **Roadmap & status** section up to date as work lands.

## What this project is

A small, self-contained simulator of a server BMC (Baseboard Management Controller),
built as a portfolio project to demonstrate server-firmware and test-infrastructure skills:
C systems code, a standards-based REST management API (DMTF Redfish), and a
test/CI pipeline with coverage, static analysis, and conformance validation.

No real hardware is needed. Sensors are simulated in software.

## Architecture

Three layers, all exercised in GitHub Actions CI:

| Layer | Language | Role |
|---|---|---|
| `sensord` | C11 | Simulated sensors (temperature, fan, power) with fault injection, served over a Unix domain socket |
| `redfishd` | Python 3.11+ / FastAPI | Implements a subset of the DMTF Redfish API; reads sensor data from `sensord` |
| `tests/` | Python / pytest | Integration, fault-injection, and Redfish conformance tests against the running stack |

Analogy: `sensord` is the thermometer and fans, `redfishd` is the butler who reports
on them, and the test layer is the auditor who questions the butler every night.

## Repository layout

```
mini-bmc/
├── sensord/
│   ├── src/              # daemon source
│   ├── tests/            # Unity unit tests
│   ├── third_party/unity # vendored Unity v2.6.0 (unmodified)
│   ├── Makefile
│   └── Dockerfile        # multi-stage: gcc build stage, slim runtime
├── redfishd/
│   ├── start.sh          # image CMD: makes the TLS certificate on first start, runs uvicorn
│   ├── app/              # FastAPI application (import name: app)
│   │   └── routers/      # one module per Redfish resource family
│   ├── tests/            # unit tests (FakeSensord, no daemon needed)
│   ├── pyproject.toml    # runtime + dev dependencies, pinned
│   └── Dockerfile
├── tests/                # integration + conformance tests against a real sensord
│   └── redfish_schemas/  # vendored DMTF JSON schemas + vendor.py to refresh them
├── scripts/              # smoke_test.sh (curl checks), service_validator.sh and
│                         # protocol_validator.sh (DMTF validators), check_protocol_report.py,
│                         # sensordctl.sh (raw sensord requests), make_fw_image.py
├── ops/coworkify/        # nightly.py (workflow definition + installer), steps/ (its Python steps)
├── platform/             # QEMU patches, Linux driver, Buildroot tree, Compose override, tests
├── docker-compose.yml
├── .github/workflows/ci.yml
└── CLAUDE.md
```

## sensord

### Build & test

```
make -C sensord            # build/sensord
make -C sensord test       # Unity unit tests
make -C sensord sanitize   # unit tests under ASan + UBSan (binary: build/asan/sensord)
make -C sensord coverage   # gcov/lcov report in build/cov/html
make -C sensord cppcheck   # static analysis, fails on findings
pytest tests/              # socket-level integration tests (SENSORD_BIN overrides the binary)
```

Source modules (`sensord/src/`):

- `json.[ch]` — minimal JSON: flat-object parser (string values only) + bounded writer
- `sensors.[ch]` — sensor table, simulation step, thresholds, fault injection (no I/O)
- `protocol.[ch]` — one request line in, one response line out (pure, unit-tested)
- `server.[ch]` — poll()-based Unix socket server, signal handling
- `hwmon.[ch]` — the hwmon backend: reads sysfs into the sensor table (Week 9)
- `main.c` — option / environment parsing

### Interface

- Transport: newline-delimited JSON over a Unix domain socket.
  Path from `-s`, else `SENSORD_SOCKET`, else `/tmp/sensord.sock`.
  Other knobs: `-S`/`SENSORD_SEED` (PRNG seed, for reproducible runs),
  `-t`/`SENSORD_TICK_MS` (tick, default 1000 ms), `-b`/`SENSORD_BACKEND` (`sim`, the default, or
  `hwmon`), `-r`/`SENSORD_HWMON_ROOT` (default `/sys/class/hwmon`). In hwmon mode each tick reads
  sysfs instead of simulating, the first read happens before the socket exists, and a root that
  cannot be opened exits with status 1.
- Sensors: `cpu_temp`, `gpu_temp`, `inlet_temp`, `psu_temp`, `psu_hotspot` (°C), `fan1_rpm`,
  `fan2_rpm` (RPM), `psu_watts` (W), `psu_vin` (V), `psu_iout` (A).
- Requests (one JSON object per line; request values must be strings):
  - `{"cmd": "read_all"}` → `{"ok": true, "sensors": [{"name": "...", "value": 42.0, "unit": "C", "status": "ok", "stuck": false}, ...]}`
  - `{"cmd": "read", "sensor": "cpu_temp"}` → `{"ok": true, "sensor": {...}}`
  - `{"cmd": "inject_fault", "sensor": "cpu_temp", "mode": "overtemp|stuck|disconnected|noise"}` → `{"ok": true}`
  - `{"cmd": "clear_faults"}` → `{"ok": true}` (all sensors return to nominal)
- `status` is one of `ok`, `warning`, `critical`, `unavailable`; derived from per-sensor
  thresholds (see `sensors.c`). An `unavailable` sensor reports `"value": null`.
- `stuck` is `true` once a sensor's value has been identical for `STUCK_TICKS` (10) consecutive
  ticks. It is judged from the values alone (full `double` precision, before the one-decimal
  rounding on the wire), never from the injected fault, and is independent of `status`.
  A healthy sensor jitters every tick, so it is never stuck; a disconnected one (NaN) neither.
  `clear_faults` resets it at once; otherwise it clears on the first tick the value moves.
- Fault semantics (take effect immediately):
  - `overtemp` — temperature sensors only; value jumps above the critical threshold
  - `stuck` — value freezes; status stays whatever it was (a silent failure, detectable only by
    watching the value over time: `"stuck": true` after `STUCK_TICKS` ticks)
  - `disconnected` — `value: null`, `status: "unavailable"`
  - `noise` — jitter ×10 around nominal
- Errors: `{"ok": false, "error": "<code>"}`, never a crash. Codes:
  `bad_request` (not a flat JSON object of strings), `missing_field`, `unknown_cmd`,
  `unknown_sensor`, `unknown_mode`, `invalid_fault_for_sensor`, `line_too_long` (> 1023 bytes;
  the rest of that line is discarded, the connection stays open), `unsupported_in_hwmon_mode`
  (`inject_fault` and `clear_faults` in hwmon mode, checked before anything else in the request;
  `clear_faults` would otherwise reset hardware readings to the simulated nominal values).
- When all client slots are taken, a new connection gets `too_many_clients`, then is
  half-closed (`shutdown(SHUT_WR)`) and kept up to 1 s (at most 4 such connections), so a
  client that writes its request late still reads the reply instead of getting `EPIPE`.
- A client that does not read its responses (send would block) is disconnected rather than
  stalling the daemon.

## redfishd

### Setup, build & test

```
python3 -m venv .venv && .venv/bin/pip install -e "./redfishd[dev]"   # one venv for everything
(cd redfishd && ../.venv/bin/pytest)       # unit tests
.venv/bin/pytest                           # integration + DMTF conformance (needs make -C sensord)
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pyrefly check && (cd redfishd && ../.venv/bin/pyrefly check)
docker compose up --build --wait                                       # REDFISH_PORT picks the host port
docker compose cp redfishd:/var/lib/redfishd/tls/cert.pem mini-bmc-ca.pem && export REDFISH_CA=mini-bmc-ca.pem
scripts/smoke_test.sh                                                  # HTTPS, verified against REDFISH_CA
PYTHONPATH=redfishd python3 scripts/make_fw_image.py 1.1.0 -o fw.bin   # demo image (--fail-selftest, --corrupt)
RSV=/tmp/dmtf/bin/rf_service_validator scripts/service_validator.sh    # DMTF Service Validator (stack running)
RPV=/tmp/dmtf/bin/rf_protocol_validator scripts/protocol_validator.sh  # DMTF Protocol Validator (stack running)
```

Run with `uvicorn --factory app.main:create_app`: importing `app.main` has no side effects
(no module-level app, no firmware directory created). Environment: `REDFISH_USERNAME`,
`REDFISH_PASSWORD`, `REDFISH_UUID`, `REDFISH_FIRMWARE_DIR` (default `/tmp/mini-bmc-firmware`;
a named volume in Compose), `REDFISH_REBOOT_SECONDS` (simulated reboot, default 3).

Modules (`redfishd/app/`): `main.py` (app factory), `config.py` (env settings),
`odata.py` (pinned @odata.type versions), `query.py` (query parameters, `$expand`), `protocol.py` (HTTP headers, JSON response class),
`errors.py` (Redfish error bodies, Base 1.24
registry subset), `sensord_client.py`, `sensor_catalog.py` (static Redfish metadata per
sensor), `power.py` (simulated host power), `sessions.py` + `auth.py`, `tasks.py`
(TaskManager), `firmware_image.py` (image format, verification), `firmware_store.py`
(A/B slots, rollback), `firmware_update.py` (update flow + Update registry subset), and `routers/`.

### Implemented (Week 2 MVP)

- `GET /redfish`, `GET /redfish/v1/` (ServiceRoot), `GET /redfish/v1/$metadata` (CSDL) and
  `GET /redfish/v1/odata` (service document) — the only unauthenticated reads (DSP0266).
  `$metadata` is generated from `odata.TYPES`; ServiceRoot links and the service document
  share `TOP_LEVEL` in `routers/service_root.py`
- `Chassis/1`, its `Sensors` collection and `Sensor` resources (modern model, not legacy
  `Thermal`); `HealthRollup` is the worst sensor health, an unreadable sensor counts as Warning.
  A sensor sensord reports as `stuck` is at least Warning (Critical stays Critical), keeps its
  last `Reading`, and gets `Status.Conditions` with `SensorEvent.1.2.InvalidSensorReading`
  (a Condition uses `Severity`, not `MessageSeverity`, and has no `@odata.type`)
- `Systems/1` with `ComputerSystem.Reset` (7 ResetTypes, advertised via AllowableValues)
- `SessionService`: login returns `X-Auth-Token` + `Location`; DELETE logs out; 1800 s idle
  timeout. HTTP Basic is accepted too. A sent token is never silently replaced by Basic.
- `AccountService` (`routers/account_service.py`), read-only: `Accounts/1` is the env account
  (`RoleId` Administrator, `Password` null, `Links.Role`), `Roles/{Administrator,Operator,ReadOnly}`
  with DSP0266's exact `AssignedPrivileges` (the Protocol Validator compares the sets). Writes are
  405 (GET-only routes). The account response comes from `protocol.with_etag()`: a weak ETag,
  SHA-256 of the canonical JSON before `@odata.etag` is added, in both the header and
  `@odata.etag` (DSP0266 requires ETags on ManagerAccount). Sensors get no ETag: readings change
  every tick. Roles are descriptive only; nothing is enforced with one Administrator account.
- Query parameters (issue #5, `query.py`): an app-wide dependency ignores unknown params without
  `$`, answers any other `$` param with 501 `QueryParameterUnsupported`, and `$expand` on a route
  outside `EXPANDABLE` (only the Sensors collection) with 400 `QueryNotSupportedOnResource`.
  `$expand` = `*` or `.`, optionally `($levels=1)`: Members become full Sensor bodies (same
  `sensor_body()` as a single GET) from one `read_all`. `~` -> 501; `$levels` other than 1 -> 400
  `QueryParameterOutOfRange`; anything else -> 400 `QueryParameterValueFormatError`.
  `ProtocolFeaturesSupported` in ServiceRoot is `query.PROTOCOL_FEATURES`. The plain collection
  still needs no sensord. Rules come from DSP0266 "Query parameter overview" (quoted in DMTF's
  Redfish-Protocol-Validator); messages from Base 1.24.0.
- HTTP headers (`protocol.py`, installed last in `create_app`): a request with an `OData-Version`
  other than 4.0 -> 412 `HeaderInvalid`; every response gets `OData-Version: 4.0` and
  `Cache-Control: no-cache`; every GET to a known path gets `Allow` (from `app.openapi()` paths:
  FastAPI 0.141 includes routers lazily, so `app.routes` does not list them); every resource body
  gets `Link: <schema>; rel=describedby` from its `@odata.type` via `RedfishJSONResponse`, the
  app's `default_response_class`. A route that builds its own response must use
  `RedfishJSONResponse`, not `JSONResponse`. POST `Sessions/Members` is the same login as POST
  `Sessions` (DSP0266).
- Every failure is a Redfish error body; sensord unreachable -> 503 + `Retry-After`
- `/docs`, `/redoc`, `/openapi.json` are disabled (they would be unauthenticated)
- Responses validated against DMTF schemas from Redfish-Publications **2026.2**
  (`tests/redfish_schemas/vendor.py` pins the tag and SHA-256)

### Implemented (Week 3: firmware update)

- Image: `MBFW` magic, format version, 2-byte manifest length, JSON manifest
  (`component`, `version`, `sha256`, optional `selftest`), payload. Checked in order: total
  size, magic, format, manifest, component, version, SHA-256. Unknown manifest keys are ignored.
  Each rejection has a stable `reason` code.
- `FirmwareStore`: `slot_a.bin` / `slot_b.bin` + `state.json` (the commit point). Writes are
  tmp + fsync + `os.replace` + directory fsync. `stage()` first marks the target slot as being
  rewritten, then writes it, then records it as the trial slot; `boot_trial()` commits or rolls
  back. At startup an unfinished trial is rolled back and a damaged active slot falls back to
  the other one; a corrupt `state.json` raises `StoreError` (the service refuses to start).
  In memory the state is one frozen `StoreState` (active, trial, slots); `_commit()` saves it,
  then swaps the reference, so readers in other threads never see a half-applied change or one
  a failed write left unsaved. A handler needing several values reads `store.state` once.
- `TaskService` + `Tasks/{id}` + `Tasks/{id}/Monitor` (DSP0266 task monitor: 202 with
  `Location` and `Retry-After` while running, then 200). `TaskEvent.1.1` messages; work raises
  `TaskFailed` for an expected failure, anything else is logged as a crash. Up to 32 tasks,
  oldest finished one evicted; all running -> `TaskLimitReached` -> 503.
- `UpdateService` with `MultipartHttpPushUri` (`UpdateService/upload`, parts
  `UpdateParameters` + `UpdateFile`; `Targets` empty or the BMC). Verification is synchronous:
  bad image -> 400 `Update.1.5.VerificationFailed` with the reason in `Resolution`, too large
  -> 413, update already running -> 409 `ResourceInUse`. Otherwise 202 + task monitor `Location`.
  A failed self-test ends the Task in `Exception` with `ActivateFailed` and the old version
  still running. Blocking file I/O runs in `asyncio.to_thread`.
- `FirmwareInventory`: `BMC` (active) and `BMC_Backup` (`Absent` / `Updating` / `StandbySpare`).
- Root `tests/`: conformance crawl includes a completed and a rolled-back Task;
  `test_firmware_update.py` checks sensors stay readable during the simulated reboot.
  The smoke test pushes a corrupt and a good image through the Compose stack.

### Fault injection (Week 3, issue #4)

`tests/test_fault_injection.py` injects every fault mode into a real sensord and checks the
Sensor status and chassis `HealthRollup` through Redfish, then that `clear_faults` restores all
of it. The stuck case starts out looking healthy and is flagged only after `STUCK_TICKS`.
The conformance crawl runs once with a flagged stuck sensor so `Conditions` are validated.

### DMTF Redfish Service Validator (Week 3)

`scripts/service_validator.sh` runs `redfish_service_validator==3.1.8` (own venv, not a
redfishd dependency) against a running Compose stack, in the CI `docker` job after the smoke
test. It first injects overtemp / disconnected / stuck faults and a firmware update that fails
its self-test, so the crawl sees Critical, null-Reading and Conditions sensors and an
`Exception` Task (the smoke test leaves a `Completed` one); faults are cleared on exit. CSDL
comes from `tests/redfish_schemas/vendor.py --csdl DIR`: the same pinned, checksummed
Redfish-Publications release as the JSON schemas, extracted at run time (not committed), and the
validator runs with `--skipschema` so it never downloads from dmtf.org. It exits non-zero only
on FAIL (WARN does not fail it); the HTML report is uploaded as the `service-validator-report`
artifact. Baseline: 0 WARN, 0 FAIL.

### DMTF Redfish Protocol Validator

`scripts/protocol_validator.sh` runs `redfish-protocol-validator==1.3.2` (same CI venv
`/tmp/dmtf`, after the Service Validator) and ignores its exit code: it fails on anything,
including what this service accepts. `scripts/check_protocol_report.py` compares the TSV report
with `KNOWN_FAILURES` (assertion ID -> reason): empty now. The roles entry went when
AccountService landed and the two TLS entries when HTTPS did (each time the check flagged them as
passing); the mechanism stays for the next accepted gap, tested with a sample list. A FAIL or WARN outside the list fails CI, and so does a
listed one that passes (remove it). Reports are uploaded with the Service Validator's as the
`dmtf-validator-reports` artifact. Its first run (2026-11) found 7 real gaps, all fixed.

### TLS

HTTPS only, on the one port (8000 in the container). `redfishd/start.sh` is the image's CMD: on
first start it makes a self-signed EC P-256 certificate (SAN `localhost`, `127.0.0.1`, 825 days)
in the `tls` named volume (`/var/lib/redfishd/tls`, key 0600, cert written last so its presence
means both are complete), then execs uvicorn with `--ssl-keyfile/--ssl-certfile`. It survives
restarts. The HEALTHCHECK verifies against that cert. Clients copy it out with
`docker compose cp redfishd:/var/lib/redfishd/tls/cert.pem mini-bmc-ca.pem` and verify against
it, never `-k`: the scripts take `REDFISH_CA` (curl `--cacert`, Protocol Validator
`--ca-bundle`); the Service Validator itself never verifies certificates (hard-coded in its
client). CI sets `REDFISH_CA` for the whole docker job. No HTTP listener, so the Protocol
Validator's HTTP probes on the same port fail to connect and the two HTTPS-only checks are
NOT_TESTED. Python code is unchanged; TestClient tests do not use TLS.

### Known limitations (by design, for now)

Self-signed certificate, no CertificateService to replace it; a single account from env vars, published read-only in AccountService with
the predefined roles (not enforced); no lockout or rate limiting on login;
sessions and Tasks live in memory and vanish on restart (installed firmware persists).
The image SHA-256 gives integrity, not authenticity: no signature check, so any logged-in
user can build an installable image. One updatable component (the BMC); the "reboot" is a
timed wait and the self-test result is a flag in the image.

## Nightly regression (Week 4)

`ops/coworkify/nightly.py` holds a Coworkify workflow and installs it over Coworkify's API
(`--print` shows it, `--run-now` starts one; `COWORKIFY_URL`, `COWORKIFY_USERNAME`,
`COWORKIFY_PASSWORD`). Each `python` step is a file in `steps/`, inlined at install time, so
`tests/test_nightly_workflow.py` can run it. Cron `0 2 * * *` (Asia/Taipei). Flow: remember the
time -> dispatch `ci.yml` with `repeat=5` -> check for 204 (`http_request` does not fail on an
error status, so an expired token gets its own notify) -> `wait_for` the run created since then
(the dispatch API returns no run id) -> green: notify; red: list jobs -> `digest` -> notify red
-> `agent_step` -> notify analysis. Red facts never depend on the model. Green also notifies, so
silence means the pipeline broke (a `wait_for` timeout notifies nobody; it fails the run in
Coworkify). Needs the Coworkify connection `github`: a fine-grained token, Actions read/write on
this repo; polling must send it (30 s polling exceeds the anonymous 60/hour). `digest` reads
annotations itself, anonymously, rather than with `for_each`: Coworkify's cascade follows
`depends_on` only, so a reduce under a branch not taken stays pending forever.

CI side: `workflow_dispatch` input `repeat` loops the integration suite; each run writes
`junit/run-N.xml`. On failure `scripts/annotate_failures.py` prints `::error` annotations, with
"failed in K of N runs" when repeated (max 10 per step, GitHub's limit). The concurrency group
includes the event, so a push cannot cancel the nightly dispatch.

## Platform layer (Weeks 5–10)

Status: Weeks 5 to 10 done (below). The sections after them are the original specification, kept as
the record of the design; where a week changed it, that week says so.

### Week 5: the image boots and reads the board sensor

```
platform/qemu/build.sh            # QEMU at QEMU_REF + patches/ -> ~/.cache/mini-bmc-platform/qemu
platform/scripts/build_image.sh   # Buildroot at BUILDROOT_REF + br2-external -> .../buildroot-output
platform/scripts/run_qemu.sh      # boot on ast2600-evb, console on the terminal (Ctrl-A X quits)
.venv/bin/pytest platform/tests   # boot test; skipped when nothing is built
```

- Pins: QEMU `v11.1.3` (`platform/qemu/QEMU_REF`), Buildroot `2026.08.2`
  (`platform/br2-external/BUILDROOT_REF`); both scripts refuse to build if the tag has moved.
  Ubuntu 22.04's QEMU 6.2 is unusable: its `ast2600-evb` reuses the AST2500 I2C layout, with no
  TMP105 on bus 8. Host packages for the QEMU build: `ninja-build pkg-config libglib2.0-dev
  libpixman-1-dev libslirp-dev python3-venv flex bison` (libslirp from Week 9; `build.sh` passes
  `--enable-slirp`, so its absence fails the build instead of leaving QEMU without networking).
- `mini_bmc_ast2600_defconfig` differs from Buildroot's `aspeed_ast2600evb_defconfig` only as its
  header lists: no U-Boot or flash image (QEMU loads `zImage`, `rootfs.cpio` and the DTB with
  `-kernel/-initrd/-dtb`; the console comes from the DTB's `bootargs`), `i2c-tools` (needs
  `BUSYBOX_SHOW_OTHERS`) and `lm-sensors`, `BR2_JLEVEL=4`, root without a password.
- `build_image.sh` runs make under `env -i` with a fixed `PATH`: on WSL the Windows PATH (spaces)
  and Anaconda (host-cmake found its Qt) broke the build. Sources, downloads and output live in
  `~/.cache/mini-bmc-platform`, outside the repo. Times on the 8-core, 5 GB WSL machine: QEMU about
  8 min, first Buildroot build 14 min, boot to login a few seconds.
- Confirmed on the booted image: Linux `i2c-8` is QEMU's `aspeed.i2c.bus.8` (`8-004d` bound to
  `lm75`, adapter `1e78a480.i2c`), so QEMU bus N is DT `&i2cN`. The TMP105 reads 0 °C (QEMU's reset
  value) until set over QMP. On `i2c-7` the EEPROM shows as `7-0050`..`7-0053`; the ADT7490 node
  (`7-002e`) gets no driver: the `adt7475` driver logs a few lines from failed reads and does not
  bind, and `i2cget` there fails. Buses 13–15 log "Error applying setting" (pinctrl not modelled):
  harmless.
- `platform/tests/test_boot.py` drives the serial console: login, `8-004d` bound to `lm75`, a
  `temp1_input` in the TMP105 range (found by hwmon name), `i2cget`, `sensors`. Command output is
  delimited by markers written as `BE''GIN` so the echoed command line (BusyBox redraws it, wrapped
  at 80 columns) can never match.

### Week 6: the MB-PSU100 device model

```
platform/qemu/build.sh            # now applies the 4 patches in platform/qemu/patches/
platform/scripts/run_qemu.sh -device mb-psu100,bus=aspeed.i2c.bus.8,address=0x58,id=psu0
(cd ~/.cache/mini-bmc-platform/qemu-src/build && make -j4 tests/qtest/qos-test && \
 QTEST_QEMU_BINARY=./qemu-system-arm ./tests/qtest/qos-test \
   -p /arm/imx25-pdk/imx.i2c/i2c-bus/mb-psu100/mb-psu100-tests)   # 8 qtests
```

- Four patches on v11.1.3: `check_limits` and `clear_faults` class hooks in `pmbus_device`, the
  device (`hw/sensor/mb_psu100.c`), its qtest. `platform/qemu/README.md` explains each and the
  design; the register map below is the spec it implements. Developed in a worktree `~/qemu-dev`
  (branch `mb-psu100` keeps the 26 step-by-step commits, `mb-psu100-v1` the squashed series).
- Framework gaps found: limits are compared as raw words (wrong for LINEAR11, hence
  `check_limits`); CLEAR_FAULTS never reaches the device (hence `clear_faults`); the default check
  skips a page whose OPERATION is off; `pmbus_cml_error()` ORs the 0x7E command code into
  STATUS_WORD (upstream bug; fix sent to qemu-devel 2026-12-08, the same one in `max34451.c`
  2026-12-23).
- Fixed LINEAR11 exponent per reading (TEMP −2, VIN −5, IOUT −4, POUT −1); the QOM setter keeps the
  exponent already in the register and rejects values outside the 11-bit mantissa. VOUT is LINEAR16
  with a read-only VOUT_MODE (writes set CML). Decoding is 64-bit (host limits up to exponent +15).
  STATUS_BYTE bits IOUT_OC and VIN_UV are set on faults only, with STATUS_WORD IOUT/POUT and INPUT.
- qos runs the tests on imx25-pdk (the ast2600 I2C controller has no qos driver) and reuses QEMU
  with a `system_reset` between tests, so `exit_reset` must restore every register, STATUS included.
  The qtests found two device bugs (OPERATION read as off; STATUS survived reset);
  `test_mixed_exponent_limit` was checked to fail without the hook.

### Week 7: the mb_psu100 driver

```
platform/scripts/build_image.sh mb-psu100-rebuild   # after editing platform/driver/
platform/scripts/build_image.sh linux-reconfigure   # after editing the board DTS or linux.fragment
make -C platform/driver                             # quick build against Buildroot's kernel tree
make -C platform/driver checkpatch                  # checkpatch.pl --strict; `sparse` runs C=2
.venv/bin/pytest platform/tests                     # 23 boot tests, driver and KUnit included
```

- `platform/driver/mb_psu100.c`: `pmbus_driver_info` (one page, all `linear`, no STATUS_VOUT), a probe
  that checks MFR_ID and MFR_MODEL (length and content) before `pmbus_do_probe()`, and the
  `read_word_data` hook: `READ_TEMPERATURE_2` reads 0xD0 and re-encodes it as LINEAR11; the twelve
  limits the chip lacks return `-ENXIO`, since they read as 0 and the core would show `in1_max = 0`.
  `pmbus.h` is private to `drivers/hwmon/pmbus`, hence the `-I` in `Kbuild`.
- The conversion (`mb_psu100.h`, shared with the test module) starts at exponent -7, where the mantissa
  is the raw value, and shifts until it fits in 10 bits: exact up to 8 °C, never negative.
- Fault log: `/sys/kernel/debug/i2c/i2c-8/8-0058/fault_log` (0-3, read from the chip on each open).
- KUnit: separate module `mb_psu100_kunit`, run by loading it. `modprobe` succeeds even when a test
  fails: read the KTAP lines in `dmesg`, as the boot test does. Both tests fail on a fixed exponent of -2.
- Board DTS `br2-external/board/mini-bmc/dts/aspeed/mini-bmc-ast2600.dts`: includes the in-tree EVB DTS
  and adds `psu@58` (`"mbmc,mb-psu100"`) under `&i2c8`. Since Linux 6.12 it must sit in the vendor
  directory, so it goes in through `BR2_LINUX_KERNEL_CUSTOM_DTS_DIR`. `linux.fragment` turns on
  `MODULES` (off in `aspeed_g5_defconfig`) and `KUNIT`.
- At boot mdev loads the driver from the device's modalias; `post-build.sh` adds debugfs to `fstab`.
- `run_qemu.sh` attaches the MB-PSU100 by default. The four `Unexpected stop during receive` lines QEMU
  prints at probe are harmless: the core tries the optional block reads 0x9B-0x9E, the device answers
  0xFF, and Linux rejects that as a length over 32 and stops.
- Found here and fixed in Week 8: reading alarms lost faults (the second alarm read 0 at 110 °C) and
  wiped MFR_FAULT_LOG. Loading the driver sends CLEAR_FAULTS, so the log starts empty.

### Week 8: faults over QMP reach hwmon

```
platform/scripts/qmp_inject.py temperature 110000   # set a reading of the running QEMU (milli-units)
platform/scripts/qmp_inject.py temperature          # print it
.venv/bin/pytest platform/tests                     # 31: boot tests and fault tests
```

- `qmp_inject.py`: QMP over the socket `run_qemu.sh` now opens (`QMP_SOCKET`, default
  `~/.cache/mini-bmc-platform/qmp.sock`): greeting, `qmp_capabilities`, one JSON command per line,
  asynchronous events skipped. `QMPInject` is also what the tests use. A refused value exits 1.
- Linux's PMBus core clears the fault behind each alarm it reads as set, and relies on the chip
  raising it again while the condition lasts. The device's `clear_faults` hook now re-runs the limit
  checks, and the device reports PMBUS_REVISION 1.3, so Linux clears one STATUS bit per alarm
  instead of sending CLEAR_FAULTS (which also wipes MFR_FAULT_LOG). That needed a fifth patch:
  QEMU stored a STATUS write as the value, so writing OT_WARN cleared OT_FAULT and kept OT_WARN;
  STATUS registers are now write-1-to-clear (PMBus 1.3.1 Part II 10.2.4; sent to qemu-devel
  2026-12-22). Not STATUS_BYTE/WORD, which 10.2.4 excludes: patch 0003 changed them too until
  2026-12-23. Known gap: their bits should follow the lower registers (10.2.5), but stay set until
  CLEAR_FAULTS, and a write to them stores the value, as upstream does.
- Latching, as PMBus requires: a bit set stays set after the reading recovers, until it is cleared
  with the condition gone. So clear after restoring the readings (the fixtures do).
- `platform/tests/test_faults.py` (8): warning and fault for OT, OC and VIN UV, both alarm read
  orders, the first fault surviving alarm reads and `sensors`, CLEAR_FAULTS while still hot and
  after, and the documented hotspot limitation. 6 of them fail on the Week 7 QEMU. Shared harness in
  `guest.py` and `conftest.py`: one boot per test module, each with its own QMP socket.
- The QEMU series is now five patches (`mb-psu100-v2` in `~/qemu-dev`; `mb-psu100-w8` keeps the steps).

### Week 9: sensord on the hwmon backend, faults reach Redfish

```
make -C sensord test                                     # hwmon backend: Unity tests on a fake sysfs
docker compose -f docker-compose.yml -f platform/compose.yml up --build --wait
docker compose -f docker-compose.yml -f platform/compose.yml exec qemu qmp_inject.py temperature 110000
.venv/bin/pytest platform/tests                          # 40, the Compose stack included (needs Docker)
```

- sensord (`hwmon.[ch]`, see Interface above): chips found by hwmon `name`; `cpu_temp` <- lm75
  `temp1`; from `mb_psu100`: `psu_watts` (`power1`), `psu_vin` (`in1`, alarms `lcrit`/`min`: the
  fault is a low input), `psu_iout` (`curr1`), `psu_temp` (`temp1`), `psu_hotspot` (`temp2`, no
  alarms: see the caveat above). Status comes from `*_crit_alarm`, then `*_warn` ones; a missing
  file reads as NaN (unavailable), never an error. New kinds `SENSOR_VOLTAGE`, `SENSOR_CURRENT`;
  in simulation the four new sensors use the register map's nominal values and limits.
- Image: Buildroot package `sensord` (cross-compiled into `br-build/`: the local-source rsync also
  copies the host's `build/`), `S90sensord` runs `sensord -b hwmon -s /run/sensord.sock`; the
  board overlay's `S91sensord-bridge` runs socat on TCP 7000. `run_qemu.sh` adds user networking
  (MAC0 = `eth0`, DHCP) and forwards `127.0.0.1:$SENSORD_PORT` (default 7000) to it.
- Compose: an **override file**, `platform/compose.yml`, not the planned profile (a profile can add
  services but not replace one, and the simulated sensord must not share the socket with the
  bridge). It adds `qemu` (QEMU and the image bind-mounted read-only from `PLATFORM_CACHE`, so its
  base image must be the distribution QEMU was built on: Ubuntu 22.04 here) and replaces `sensord`
  with socat (`network_mode: service:qemu`, UID 10001), healthy once the guest's sensord answers
  `read_all`. redfishd is unchanged.
- The chassis `HealthRollup` is Warning at nominal readings on this stack (decided 2026-12-19, kept):
  QEMU has no GPU, inlet sensor or fans, and redfishd counts an unavailable sensor as Warning. A
  later option: report sensors with no hardware as `State: Absent`, outside the rollup.
- sensord reads the PSU's alarms every second, as `test_faults.py` does: no conflict, since a fault
  still present is raised again at once (Week 8); a latched one after recovery is cleared by
  whoever reads it first, so sensord reports it for one tick.
- Tests: `test_sensord.py` (6, in the guest and through the port forward) and `test_stack.py` (3:
  the Compose stack under its own project name and port, QMP overtemp -> Warning, then Critical
  `HealthRollup`; brought down afterwards).

### Week 10: the platform in CI

```
.github/workflows/ci.yml   # jobs platform-qemu, platform-image (build + cache), platform (tests, validators)
PLATFORM_REQUIRED=1 .venv/bin/pytest platform/tests     # as CI runs it: a missing build fails, not skips
```

- `platform-qemu` and `platform-image` run in parallel. Each caches only what a boot needs
  (`qemu-system-arm`; `zImage`, `rootfs.cpio`, the DTB: about 43 MB compressed), keyed on every
  input: QEMU on `QEMU_REF`, `build.sh`, the patches and the OS (the binary links against it); the
  image on `br2-external/`, `driver/`, `build_image.sh` and sensord's `Makefile` and `src/` (the
  image contains them). `actions/cache/restore` with `lookup-only` ends a job on a hit without
  downloading; `cache/save` runs right after the build, so a later failure keeps it. A pull request
  reads main's caches but not the reverse: the first main run after a change rebuilds. Measured on
  GitHub (2026-12-20, cold): QEMU 4:40, image 16:10, the `platform` job 2:08. Rehearsed first in
  an `ubuntu:24.04` container with the same package lists.
- `platform` restores both (`fail-on-cache-miss`; the paths must be spelled exactly as when saved,
  they are part of the cache version), installs QEMU's runtime libraries, runs `platform/tests` with
  `PLATFORM_REQUIRED=1` (`guest.skip_or_fail`: in CI a skip would make a broken cache look green)
  and `PLATFORM_BASE=ubuntu:24.04` (the qemu container's base, a `compose.yml` build arg, default
  22.04: it must match where QEMU was built). Then, even after a failed test, it starts the stack
  with `COMPOSE_FILE=docker-compose.yml:platform/compose.yml` and runs both DMTF validators;
  reports in `platform-validator-reports`. `test_stack.py` prints the container logs when the
  stack does not come up.
- `service_validator.sh` sees the `qemu` service and sets the PSU to 110 °C over QMP (back to
  45 °C on exit) instead of calling sensord. Unreadable sensors are there already (no fans in
  QEMU); there is no stuck shape on this stack. Locally: platform 374 PASS, simulated 385 PASS,
  Protocol Validator 241 PASS, all with 0 WARN and 0 FAIL. Fixed with it: `curl | grep -q` under
  `pipefail` could fail when grep exited first (shellcheck SC2337).
- Not in CI yet: the QEMU qtests (10). They could run in `platform-qemu` on a cache miss, exactly
  when the patches change.
- Nightly: a cold run adds about 20 minutes, inside its 60-minute `wait_for`.

### Goal

Replace the software-simulated sensors with a real Linux driver stack on an emulated BMC
SoC, so a reading travels register → kernel driver → hwmon sysfs → `sensord` → Redfish:

```
Redfish client
  → redfishd                      (host, Compose; unchanged)
  → socat bridge                  (host ⇄ guest, TCP over QEMU user networking)
  → sensord --backend hwmon       (cross-compiled for ARM, runs in the guest)
  → /sys/class/hwmon/*
  → mb_psu100 PMBus driver        (out-of-tree Linux module, ours)
  → AST2600 I2C controller        (QEMU, upstream)
  → MB-PSU100 device model        (QEMU, ours)
  on QEMU machine ast2600-evb, image built with Buildroot
```

### Design decisions

- **The chip is fictional (MB-PSU100).** Modelling a real chip (e.g. ADM1272) would leave
  nothing to write on the Linux side: upstream already has the driver. The fictional chip has
  standard PMBus commands plus manufacturer-specific ones, so the driver must use the PMBus
  core's hooks the way real vendor drivers do.
- **The QEMU device is a patch series** against a pinned QEMU tag (`platform/qemu/QEMU_REF`).
  QEMU has no out-of-tree device API. The device is attached on the command line
  (`-device mb-psu100,bus=aspeed.i2c.bus.N,address=0x58,id=psu0`), so the machine code is not
  patched.
- **The driver is an out-of-tree module**, built by a Buildroot `BR2_EXTERNAL` package, bound
  through the device tree. Debug fallback without DT:
  `echo mb_psu100 0x58 > /sys/bus/i2c/devices/i2c-N/new_device`.
- **redfishd stays out of the guest.** FastAPI in a Buildroot image is heavy and not the point.
  `sensord` and `redfishd` stay unchanged on their socket protocol; two `socat` processes carry it.
  In the guest: `TCP-LISTEN:7000,fork UNIX-CONNECT:/run/sensord.sock`. Outside, both QEMU and the
  other socat are Compose services in `platform/compose.yml` (an override file; Week 9 says why
  not a profile): `qemu` (port 7000 forwarded with `hostfwd` to its own loopback) and the bridge,
  which takes the `sensord` service's place (`network_mode: service:qemu`, so it reaches that
  loopback; it shares the sensord socket volume with redfishd). A socat run directly on the
  host could not easily reach the socket inside the named volume, and nothing is published on the
  host network. No auth on the TCP hop: it never leaves the `qemu` service's network namespace.
- **Fault injection moves to QEMU.** In hwmon mode `sensord` cannot change hardware;
  `inject_fault` and `clear_faults` return `unsupported_in_hwmon_mode`. Faults are set on the device model through
  QMP (`qom-set /machine/peripheral/psu0 <property> <value>`), wrapped by
  `platform/scripts/qmp_inject.py`.
- **Licensing.** `platform/driver/` and `platform/qemu/patches/` are GPL-2.0 (kernel and QEMU
  require it); the rest of the repo stays MIT. State this in the README License section.

### MB-PSU100 register map (PMBus 1.3, default address 0x58)

| Cmd | Name | Format | Notes |
|---|---|---|---|
| 0x03 | CLEAR_FAULTS | send byte | clears STATUS_* and MFR_FAULT_LOG |
| 0x19 | CAPABILITY | byte | 0x20 (no PEC, 100 kHz) |
| 0x20 | VOUT_MODE | byte | linear, exponent −9 |
| 0x46 / 0x4A | IOUT_OC_FAULT/WARN_LIMIT | LINEAR11 | default 40 A / 35 A |
| 0x4F / 0x51 | OT_FAULT/WARN_LIMIT | LINEAR11 | default 105 °C / 90 °C |
| 0x58 / 0x59 | VIN_UV_WARN/FAULT_LIMIT | LINEAR11 | default 11.4 V / 10.8 V (−5 % / −10 %); fault when READ_VIN falls below |
| 0x78 / 0x79 | STATUS_BYTE / STATUS_WORD | byte / word | standard bits |
| 0x98 | PMBUS_REVISION | byte | 0x33 (1.3): Linux clears single STATUS bits, not the whole chip |
| 0x7B / 0x7C / 0x7D | STATUS_IOUT / STATUS_INPUT / STATUS_TEMPERATURE | byte | warn and fault bits; writing 1 clears a bit |
| 0x7E | STATUS_CML | byte | bit 7: invalid or unsupported command |
| 0x88 | READ_VIN | LINEAR11 | nominal 12.0 V |
| 0x8B | READ_VOUT | LINEAR16 | nominal 1.0 V |
| 0x8C | READ_IOUT | LINEAR11 | nominal 20 A |
| 0x8D | READ_TEMPERATURE_1 | LINEAR11 | nominal 45 °C |
| 0x96 | READ_POUT | LINEAR11 | derived: VOUT × IOUT |
| 0x99 / 0x9A | MFR_ID / MFR_MODEL | block | "MBMC" / "MB-PSU100" |
| 0xD0 | MFR_READ_HOTSPOT | u16, 1/128 °C | **not** LINEAR11; exposed as `temp2_input` (see below) |
| 0xD1 | MFR_FAULT_LOG | byte | first fault since CLEAR_FAULTS (0 none, 1 OT, 2 OC, 3 VIN UV), kept until cleared; exposed in debugfs, not hwmon |

Unknown commands are ACKed, not NACKed: QEMU's SMBus layer (`smbus_i2c_send` in
`hw/i2c/smbus_slave.c`) ACKs every byte, and a read has no NACK from the device anyway. So an
unknown command sets `STATUS_CML` bit 7 (`PB_CML_FAULT_INVALID_CMD`) and the CML bit of
`STATUS_WORD`, as many real parts do, and a read of it returns 0xFF; reads of write-only
commands return 0xFF too. The framework's `pmbus_cml_error()` is static, so the device sets the
bits itself. CLEAR_FAULTS clears them.

How the driver exposes 0xD0: the PMBus core's `read_word_data` hook returns a **raw register
word**, which the core then decodes with the format of that sensor class (LINEAR11 for
temperature on this chip). So the driver sets `PMBUS_HAVE_TEMP2`, intercepts
`PMBUS_READ_TEMPERATURE_2` (0x8E) in the hook, reads 0xD0 and **re-encodes the value as
LINEAR11** before returning it; it does not return millidegrees. KUnit tests that encoding
(round trip, rounding, negative values, the u16 range). Caveat (Linux 6.16
`pmbus_core.c`, checked in the guest): temp2's limit attributes are temp1's `OT_*_LIMIT` registers, and
the hook cannot hide them for temp2 only. `temp2_*_alarm` needs the OT bit of `STATUS_TEMPERATURE` *and*
temp2 itself over the limit; the chip never compares the hotspot, so a hot hotspot alone raises no alarm.
Documented rather than hidden; fault tests use temp1.
QOM properties (all settable over QMP): `vin`, `vout`, `iout`, `temperature`, `hotspot`
(milli-units), so a test can push a value over a limit and watch the STATUS bits follow.

### Components and tests

| Component | Where | Tests |
|---|---|---|
| QEMU device | `platform/qemu/patches/` | QEMU qtest (`tests/qtest/mb_psu100-test.c`, modelled on `adm1272-test.c`): every register, limits, STATUS bits, CLEAR_FAULTS; QEMU's `checkpatch.pl` |
| Linux driver | `platform/driver/mb_psu100.c` | KUnit for the hotspot conversion and fault-code decoding (module loaded in the guest); `checkpatch.pl --strict`; `make C=1` (sparse) |
| Image | `platform/br2-external/` | boot test: login prompt, `mb_psu100` bound, `sensors` output |
| sensord hwmon backend | `sensord/src/hwmon.[ch]` | Unity tests against a fake sysfs tree in a temp dir (no QEMU needed), plus the existing ASan/UBSan and cppcheck runs |
| End to end | `platform/tests/` | pytest boots QEMU, injects over QMP, asserts on sysfs (dropbear SSH, test image only) and on Redfish; then the existing conformance suite and both DMTF validators against the platform stack |

sensord in hwmon mode: sensors are found by the hwmon `name` attribute, not by `hwmonN` index
(the index is not stable). Mapping: `cpu_temp` ← the board's TMP105 (`temp1_input`);
`psu_watts` ← `mb_psu100/power1_input`; new `psu_vin`, `psu_iout`, `psu_temp`, `psu_hotspot`.
Sensors with no hardware (fans, until the stretch goal) report `unavailable`. Status comes from
the hwmon alarm files (`*_crit_alarm`, `*_max_alarm`) rather than sensord's own thresholds.
No stuck detection in hwmon mode (decided 2026-12-18): QEMU's devices return a constant value
until set over QMP, so every sensor would be flagged after `STUCK_TICKS`, and a real quantized
sensor (TMP105: 0.5 °C steps) can read the same for longer in a stable room. Hardware faults come
from the chip's alarms instead. New sensors must be added to redfishd's
`CATALOG`; the existing contract test (issue #2) enforces this.

### Planned layout

```
platform/
├── qemu/          # QEMU_REF, patches/, build.sh (applies patches, builds qemu-system-arm)
├── driver/        # mb_psu100.c, mb_psu100_kunit.c, Kbuild, Makefile
├── br2-external/  # external.desc, Config.in, external.mk, configs/mini_bmc_ast2600_defconfig,
│                  # package/{mb-psu100,sensord}/, board/mini-bmc/ (dts, rootfs-overlay, post-build.sh)
├── scripts/       # run_qemu.sh, qmp_inject.py
├── compose/       # qemu.Dockerfile, bridge.Dockerfile (compose.yml, next to it, uses them)
└── tests/         # end-to-end pytest suite
```

### Weekly plan

| Week | Work | Done when |
|---|---|---|
| 5 | Buildroot `BR2_EXTERNAL` tree derived from `aspeed_ast2600evb_defconfig`; boot it on stock QEMU `ast2600-evb`; read the board's TMP105; `run_qemu.sh` | `cat /sys/class/hwmon/hwmon*/temp1_input` prints a value; boot documented step by step |
| 6 | MB-PSU100 QEMU device + qtest, as a patch on `QEMU_REF` | qtest passes; `i2cget -y N 0x58 0x8d w` in the guest returns the LINEAR11 temperature |
| 7 | `mb_psu100` driver: PMBus core, `read_word_data` hook for 0xD0, debugfs fault log, DT binding, KUnit | `sensors` shows VIN, VOUT, IOUT, POUT, temp1, temp2 with correct values; KUnit green |
| 8 | Fault path: `qmp_inject.py`; alarms in sysfs | Pushing `temperature` over OT_WARN sets `temp1_max_alarm`; over OT_FAULT sets `temp1_crit_alarm` and MFR_FAULT_LOG = 1 |
| 9 | sensord `--backend hwmon`, Buildroot package, socat bridge, Compose override `platform/compose.yml` | Injecting overtemp makes the Redfish chassis report `HealthRollup: Critical` |
| 10 | CI job `platform`: cached Buildroot output and QEMU build, boot, end-to-end suite, DMTF validators; README architecture diagram | CI green; README explains the platform stack |

Stretch: a fan controller with its own (non-PMBus) hwmon driver to feed `fan1_rpm`/`fan2_rpm`
and accept `pwm1`; a write about writing the QEMU device; send the device model upstream.

### Facts checked while writing this (2026-11-30) and risks

- Buildroot ships `configs/aspeed_ast2600evb_defconfig`: Bootlin ARMv7 glibc toolchain, Linux
  6.16.7 with `aspeed_g5_defconfig` and in-tree DTS `aspeed/aspeed-ast2600-evb`, U-Boot from
  `github.com/openbmc/u-boot` at a pinned commit, CPIO rootfs.
- QEMU's `ast2600-evb` machine (`hw/arm/aspeed_ast2600_evb.c`) puts an EEPROM on I2C bus 7
  (0x50) and a TMP105 on bus 8 (0x4d). Linux 6.16's `aspeed-ast2600-evb.dts` has matching nodes:
  `national,lm75` at 0x4d under `&i2c8`, `atmel,24c08` at 0x50 and `adi,adt7490` at 0x2e under
  `&i2c7` (QEMU does not model the ADT7490, so expect that probe to fail harmlessly).
  `aspeed_g5_defconfig` has `SENSORS_LM75=y`, `PMBUS=y`, `I2C_CHARDEV=y`. So QEMU bus N should
  be DT `&i2cN` and the TMP105 should bind with no DT change; Week 5 confirms it on a booted
  image, with `new_device` as the fallback. The image needs `i2c-tools` and `lm-sensors`
  (`BR2_PACKAGE_I2C_TOOLS`, `BR2_PACKAGE_LM_SENSORS`) for `i2cget` and `sensors`.
- QEMU has a PMBus device base (`include/hw/i2c/pmbus_device.h`) with models to copy from
  (`hw/sensor/adm1272.c`, `max34451.c`, `isl_pmbus_vr.c`) and their qtests.
- A first Buildroot build takes 30–60 minutes and several GB: build inside the WSL2 Linux
  filesystem, not under `/mnt/c`. GitHub runners have no KVM, so ARM emulation is TCG only:
  allow minutes for boot in CI timeouts, and cache the Buildroot output keyed on the defconfig
  and external tree.

## Conventions

- Develop and test on Linux (WSL2 or a container), not native Windows.
- C: C11, `-Wall -Wextra -Werror`; unit tests with Unity; coverage with gcov/lcov;
  static analysis with cppcheck; run tests under AddressSanitizer and UBSan in CI.
- Python: 3.11+, FastAPI, pytest, ruff with an explicitly pinned rule set in
  `pyproject.toml` (`[tool.ruff.lint] select = [...]`) so results do not drift across ruff versions;
  pyrefly for types (configs in both `pyproject.toml` files; each resolves its own `conftest`).
- Redfish responses are plain dicts; correctness is checked against the official schemas,
  not against our own models. Unit tests still pin values schemas cannot (e.g. UCUM units).
- FastAPI dependencies that touch shared state are `async def` (plain `def` runs in a thread pool).
- Every feature lands together with its tests. CI must stay green on `main`.
- Validate Redfish responses against the official DMTF JSON schemas.
- Do not name anything `openbmc`; that is an unrelated Linux Foundation project.

## Roadmap & status

- [x] **Week 0** — GitHub Actions CI added to the author's existing repos (Coworkify, Codoctopus); both green
- [x] **Week 1** — `sensord`: C daemon, socket protocol above, Unity tests, Makefile, coverage, cppcheck, sanitizers, CI
- [x] **Week 2** — `redfishd` MVP endpoints, pytest suite, schema validation, Docker Compose, CI → **MVP done**
- [x] **Week 3** — firmware update + rollback (UpdateService, TaskService, A/B slots), fault-injection tests (stuck detection, issue #4), DMTF Redfish Service Validator in CI
- [x] **Week 4 (stretch)** — nightly regression run scheduled by Coworkify; failed-log triage via a Codoctopus agent step (live: green run and refused dispatch; the red path with the model has only run against fake GitHub and model)
- [x] **Week 5** — platform: Buildroot image for QEMU `ast2600-evb`, boots and reads the board's TMP105 through hwmon
- [x] **Week 6** — platform: MB-PSU100 PMBus device model for QEMU (patch series on v11.1.3, two framework hooks), 8 qtests
- [x] **Week 7** — platform: `mb_psu100` Linux PMBus driver (temp2 hook, debugfs fault log), board DTS, KUnit; loaded at boot by mdev
- [x] **Week 8** — platform: fault injection over QMP (`qmp_inject.py`), hwmon alarms and fault log; QEMU device clears faults the way Linux expects
- [x] **Week 9** — platform: `sensord -b hwmon` in the guest, bridged to redfishd through Compose; an overtemp set over QMP turns the Redfish chassis Critical
- [x] **Week 10** — platform in CI: QEMU and the guest image built and cached, 40 platform tests, both DMTF validators on the platform stack; README platform section and diagram

## References

- DMTF Redfish specification (DSP0266) and Redfish JSON schemas
- DMTF Redfish-Service-Validator (open-source conformance tool)
- DMTF Redfish Mockup Server (reference behaviour for comparison)
