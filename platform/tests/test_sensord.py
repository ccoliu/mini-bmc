"""sensord runs in the guest on the hwmon backend, behind the socat bridge (Week 9).

    pytest platform/tests     # after platform/qemu/build.sh and platform/scripts/build_image.sh

Requests go over sensord's Unix socket and the bridge's TCP port 7000 from inside the guest,
and from the host through QEMU's port forward: the path redfishd's will take.
"""

from __future__ import annotations

import json
import socket
import time
from collections.abc import Iterator
from typing import Any

import pytest
from guest import Console, QMPInject

PSU = "/machine/peripheral/psu0"
NOMINAL = {"temperature": 45_000, "hotspot": 55_000, "vin": 12_000, "vout": 1_000, "iout": 20_000}
UNIX = "UNIX-CONNECT:/run/sensord.sock"
BRIDGE = "TCP:127.0.0.1:7000"
# sensord reads hwmon once a second, and the PMBus core caches readings for about as long.
SETTLE_SECONDS = 5


def request(console: Console, req: dict[str, str], via: str = UNIX) -> dict[str, Any]:
    status, output = console.run(f"echo '{json.dumps(req)}' | socat -t 2 - {via}")
    assert status == 0, output
    return json.loads(output)


def sensors(console: Console, via: str = UNIX) -> dict[str, dict[str, Any]]:
    resp = request(console, {"cmd": "read_all"}, via)
    assert resp["ok"] is True, resp
    return {s["name"]: s for s in resp["sensors"]}


@pytest.fixture
def nominal(console: Console, qmp: QMPInject) -> Iterator[None]:
    def restore() -> None:
        for name, value in NOMINAL.items():
            qmp.execute("qom-set", path=PSU, property=name, value=value)
        # CLEAR_FAULTS once the readings are back, or a latched fault would stay.
        status, output = console.run("i2cset -f -y 8 0x58 0x03")
        assert status == 0, output

    restore()
    yield
    restore()


def test_sensord_runs_on_the_hwmon_backend(console: Console) -> None:
    status, output = console.run("tr '\\0' ' ' < /proc/$(pidof sensord)/cmdline")
    assert status == 0, output
    assert "-b hwmon" in output


def test_read_all_reports_the_hardware(console: Console) -> None:
    by_name = sensors(console)
    # The board's TMP105 reads 0 °C until set over QMP; QEMU does not model the fans.
    assert by_name["cpu_temp"]["status"] == "ok"
    assert by_name["psu_vin"]["value"] == pytest.approx(12.0, abs=0.1)
    assert by_name["psu_iout"]["value"] == pytest.approx(20.0, abs=0.1)
    assert by_name["psu_temp"]["value"] == pytest.approx(45.0, abs=0.5)
    assert by_name["psu_hotspot"]["value"] == pytest.approx(55.0, abs=0.5)
    assert by_name["psu_watts"]["value"] == pytest.approx(20.0, abs=0.5)  # VOUT x IOUT
    for name in ("fan1_rpm", "fan2_rpm", "gpu_temp", "inlet_temp"):
        assert (by_name[name]["value"], by_name[name]["status"]) == (None, "unavailable")
    assert not any(s["stuck"] for s in by_name.values())


def test_the_bridge_serves_the_same_protocol(console: Console) -> None:
    assert set(sensors(console, via=BRIDGE)) == set(sensors(console))


def test_the_host_reaches_sensord_through_the_port_forward(
    console: Console, sensord_port: int
) -> None:
    with socket.create_connection(("127.0.0.1", sensord_port), timeout=10) as conn:
        conn.sendall(b'{"cmd": "read_all"}\n')
        reply = conn.makefile("rb").readline()
    resp = json.loads(reply)
    assert resp["ok"] is True, resp
    assert {s["name"] for s in resp["sensors"]} == set(sensors(console))


def test_fault_commands_are_refused(console: Console) -> None:
    req = {"cmd": "inject_fault", "sensor": "psu_temp", "mode": "overtemp"}
    assert request(console, req) == {"ok": False, "error": "unsupported_in_hwmon_mode"}
    assert request(console, {"cmd": "clear_faults"}) == {
        "ok": False,
        "error": "unsupported_in_hwmon_mode",
    }


@pytest.mark.usefixtures("nominal")
def test_over_temperature_set_over_qmp_reaches_sensord(console: Console, qmp: QMPInject) -> None:
    qmp.execute("qom-set", path=PSU, property="temperature", value=110_000)  # over OT_FAULT 105
    deadline = time.monotonic() + SETTLE_SECONDS
    while True:
        psu_temp = sensors(console)["psu_temp"]
        if psu_temp["status"] == "critical" or time.monotonic() > deadline:
            break
        time.sleep(0.5)
    assert psu_temp["status"] == "critical", psu_temp
    assert psu_temp["value"] == pytest.approx(110.0, abs=0.5)
