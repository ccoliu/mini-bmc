"""End to end on the emulated BMC: a fault set in the QEMU device reaches Redfish (Week 9).

    pytest platform/tests     # also needs Docker with Compose

Brings up the Compose stack with platform/compose.yml (redfishd unchanged, sensord in the guest)
under its own project name and port, so a stack already running is left alone, and removes it
afterwards. Faults go in the way a person sets them: qmp_inject.py in the qemu container.

The chassis HealthRollup is Warning even at nominal readings: QEMU models no GPU, inlet sensor
or fans, so those sensors are unavailable, which redfishd counts as Warning.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import ssl
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from guest import NEEDED, skip_or_fail

ROOT = Path(__file__).resolve().parents[2]
UP_TIMEOUT = 900  # image builds on a cold cache, then a TCG boot
SETTLE_SECONDS = 20  # sensord's tick, the PMBus core's cache, redfishd's read
NOMINAL_TEMPERATURE = 45_000
CHASSIS = "/redfish/v1/Chassis/1"
PSU_TEMP = "/redfish/v1/Chassis/1/Sensors/psu_temp"


class Stack:
    def __init__(self, tmp: Path) -> None:
        self.project = f"mini-bmc-e2e-{os.getpid()}"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.ca = tmp / "ca.pem"
        self.env = {**os.environ, "REDFISH_PORT": str(self.port)}
        auth = base64.b64encode(b"admin:admin").decode()
        self.headers = {"Authorization": f"Basic {auth}"}
        self.tls: ssl.SSLContext | None = None

    def compose(self, *args: str, timeout: float = 120) -> str:
        cmd = ["docker", "compose", "-p", self.project]
        cmd += ["-f", "docker-compose.yml", "-f", "platform/compose.yml", *args]
        done = subprocess.run(
            cmd, cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=timeout
        )
        assert done.returncode == 0, f"{' '.join(cmd)}:\n{done.stdout}{done.stderr}"
        return done.stdout

    def up(self) -> None:
        try:
            self.compose("up", "--build", "--wait", timeout=UP_TIMEOUT)
        except (AssertionError, subprocess.TimeoutExpired):
            # The containers are gone once the fixture is done: show why now (the guest's
            # serial console is in qemu's log).
            print(self.compose("logs", "--no-color", "--tail", "200"))
            raise
        self.compose("cp", "redfishd:/var/lib/redfishd/tls/cert.pem", str(self.ca))
        self.tls = ssl.create_default_context(cafile=str(self.ca))

    def down(self) -> None:
        self.compose("down", "--volumes")

    def set(self, prop: str, value: int) -> None:
        self.compose("exec", "-T", "qemu", "qmp_inject.py", prop, str(value))

    def get(self, path: str) -> dict[str, Any]:
        req = urllib.request.Request(f"https://localhost:{self.port}{path}", headers=self.headers)
        with urllib.request.urlopen(req, context=self.tls, timeout=10) as resp:
            return json.load(resp)

    def wait_for(self, path: str, key: str, expected: str) -> dict[str, Any]:
        """GETs path until its Status[key] is expected; returns the last body."""
        deadline = time.monotonic() + SETTLE_SECONDS
        while True:
            body = self.get(path)
            if body["Status"].get(key) == expected or time.monotonic() > deadline:
                return body
            time.sleep(1)


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    missing = [str(p) for p in NEEDED if not p.exists()]
    if missing:
        skip_or_fail(f"platform not built (missing {', '.join(missing)})")
    if shutil.which("docker") is None:
        skip_or_fail("no docker")
    stack = Stack(tmp_path_factory.mktemp("stack"))
    try:
        stack.up()
        yield stack
    finally:
        stack.down()


@pytest.fixture
def nominal(stack: Stack) -> Iterator[None]:
    yield
    # Back to nominal. sensord reads the latched alarms every second; on PMBus 1.3 Linux clears
    # each one it reads, and with the condition gone the chip does not raise it again.
    stack.set("temperature", NOMINAL_TEMPERATURE)
    assert stack.wait_for(PSU_TEMP, "Health", "OK")["Status"]["Health"] == "OK"


def test_redfish_reports_the_psu(stack: Stack) -> None:
    sensors = stack.get("/redfish/v1/Chassis/1/Sensors?$expand=.")["Members"]
    by_id = {s["Id"]: s for s in sensors}
    expected = {"psu_vin": 12.0, "psu_iout": 20.0, "psu_temp": 45.0, "psu_watts": 20.0}
    for sensor_id, reading in expected.items():
        assert by_id[sensor_id]["Reading"] == pytest.approx(reading, abs=0.5), by_id[sensor_id]
        assert by_id[sensor_id]["Status"]["Health"] == "OK"
    for sensor_id in ("gpu_temp", "inlet_temp", "fan1_rpm", "fan2_rpm"):
        assert by_id[sensor_id]["Reading"] is None
    assert stack.get(CHASSIS)["Status"]["HealthRollup"] == "Warning"  # see the module docstring


@pytest.mark.usefixtures("nominal")
def test_over_temperature_warning_reaches_redfish(stack: Stack) -> None:
    stack.set("temperature", 95_000)  # over OT_WARN (90), under OT_FAULT (105)
    sensor = stack.wait_for(PSU_TEMP, "Health", "Warning")
    assert sensor["Status"]["Health"] == "Warning", sensor
    assert sensor["Reading"] == pytest.approx(95.0, abs=0.5)


@pytest.mark.usefixtures("nominal")
def test_over_temperature_fault_turns_the_chassis_critical(stack: Stack) -> None:
    stack.set("temperature", 110_000)  # over OT_FAULT (105)
    chassis = stack.wait_for(CHASSIS, "HealthRollup", "Critical")
    assert chassis["Status"]["HealthRollup"] == "Critical", chassis
    sensor = stack.get(PSU_TEMP)
    assert sensor["Status"]["Health"] == "Critical", sensor
    assert sensor["Reading"] == pytest.approx(110.0, abs=0.5)
