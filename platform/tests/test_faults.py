"""Faults pushed into the MB-PSU100 over QMP show up as hwmon alarms and in the fault log (Week 8).

    pytest platform/tests     # needs a QEMU built from platform/qemu/patches/ (build.sh)

Each test starts from nominal readings and a cleared chip, sets readings the way qmp_inject.py
does, and reads the result the way a BMC does: hwmon alarm files and debugfs.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from guest import Console, QMPInject

PSU = "/machine/peripheral/psu0"
HWMON = "/sys/bus/i2c/devices/8-0058/hwmon/hwmon*"
FAULT_LOG = "/sys/kernel/debug/i2c/i2c-8/8-0058/fault_log"
NOMINAL = {"temperature": 45_000, "hotspot": 55_000, "vin": 12_000, "vout": 1_000, "iout": 20_000}
FAULT_OT, FAULT_OC, FAULT_VIN_UV = 1, 2, 3  # MFR_FAULT_LOG codes


class Psu:
    """The MB-PSU100 seen from both sides: QMP to set readings, the guest to read the result."""

    def __init__(self, console: Console, qmp: QMPInject) -> None:
        self.console = console
        self.qmp = qmp

    def set(self, **readings: int) -> None:
        for name, value in readings.items():
            self.qmp.execute("qom-set", path=PSU, property=name, value=value)

    def alarms(self, *names: str) -> dict[str, int]:
        """Reads hwmon alarm files, in the order given (each read clears what it reports)."""
        return {name: int(self.guest(f"cat {HWMON}/{name}_alarm")) for name in names}

    def fault_log(self) -> int:
        return int(self.guest(f"cat {FAULT_LOG}"))

    def clear_faults(self) -> None:
        self.guest("i2cset -f -y 8 0x58 0x03")  # CLEAR_FAULTS, a send byte

    def guest(self, command: str) -> str:
        status, output = self.console.run(command)
        assert status == 0, output
        return output


@pytest.fixture
def psu(console: Console, qmp: QMPInject) -> Iterator[Psu]:
    psu = Psu(console, qmp)
    psu.set(**NOMINAL)
    psu.clear_faults()  # after the readings are back: a fault still present would come back
    assert psu.fault_log() == 0
    yield psu
    psu.set(**NOMINAL)


def test_over_temperature_warning(psu: Psu) -> None:
    psu.set(temperature=95_000)  # OT_WARN 90 C, OT_FAULT 105 C
    assert psu.alarms("temp1_max", "temp1_crit") == {"temp1_max": 1, "temp1_crit": 0}
    assert psu.fault_log() == 0  # a warning is not a fault


@pytest.mark.parametrize("order", [("temp1_max", "temp1_crit"), ("temp1_crit", "temp1_max")])
def test_over_temperature_fault(psu: Psu, order: tuple[str, str]) -> None:
    # Reading one alarm makes the core clear its bit; with the condition still present the chip
    # must raise it again, or the alarm read second would be 0 (the Week 7 bug).
    psu.set(temperature=110_000)
    assert psu.alarms(*order) == {"temp1_max": 1, "temp1_crit": 1}
    assert psu.alarms(*order) == {"temp1_max": 1, "temp1_crit": 1}
    assert psu.fault_log() == FAULT_OT


def test_over_current(psu: Psu) -> None:
    psu.set(iout=36_000)  # IOUT_OC_WARN 35 A, IOUT_OC_FAULT 40 A
    assert psu.alarms("curr1_max", "curr1_crit") == {"curr1_max": 1, "curr1_crit": 0}
    psu.set(iout=41_000)
    assert psu.alarms("curr1_max", "curr1_crit") == {"curr1_max": 1, "curr1_crit": 1}
    assert psu.fault_log() == FAULT_OC


def test_input_under_voltage(psu: Psu) -> None:
    psu.set(vin=11_200)  # VIN_UV_WARN 11.4 V, VIN_UV_FAULT 10.8 V: lower is worse
    assert psu.alarms("in1_min", "in1_lcrit") == {"in1_min": 1, "in1_lcrit": 0}
    psu.set(vin=10_500)
    assert psu.alarms("in1_min", "in1_lcrit") == {"in1_min": 1, "in1_lcrit": 1}
    assert psu.fault_log() == FAULT_VIN_UV


def test_fault_log_keeps_the_first_fault_while_alarms_are_read(psu: Psu) -> None:
    # PMBus 1.3: Linux clears the one STATUS bit behind each alarm it reads, not the whole chip,
    # so neither reading alarms nor running sensors may reset the log.
    psu.set(iout=41_000)
    psu.set(temperature=110_000)
    psu.alarms("curr1_crit", "temp1_max", "temp1_crit")
    psu.guest("sensors >/dev/null")
    psu.set(**NOMINAL)
    psu.guest("sensors >/dev/null")
    assert psu.fault_log() == FAULT_OC


def test_clear_faults_resets_the_log_once_the_fault_is_gone(psu: Psu) -> None:
    psu.set(temperature=110_000)
    psu.clear_faults()  # still hot: the fault comes back, and so does the log entry
    assert psu.fault_log() == FAULT_OT
    psu.set(**NOMINAL)
    psu.clear_faults()
    assert psu.fault_log() == 0
    assert psu.alarms("temp1_max", "temp1_crit") == {"temp1_max": 0, "temp1_crit": 0}


def test_a_hot_hotspot_alone_raises_no_alarm(psu: Psu) -> None:
    # Documented limitation: temp2 shares temp1's OT limits and status bits, and the chip never
    # compares the hotspot, so only temp2_input shows it.
    psu.set(hotspot=120_000)
    assert psu.alarms("temp2_max", "temp2_crit") == {"temp2_max": 0, "temp2_crit": 0}
