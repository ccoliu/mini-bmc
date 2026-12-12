"""Boots the guest image and reads the board's temperature sensor through hwmon (Week 5).

    pytest platform/tests     # after platform/qemu/build.sh and platform/scripts/build_image.sh

Skipped when the QEMU build or the image is missing, so a plain `pytest` (which collects only
tests/) never boots anything. One boot per module; the tests talk to it over the serial console.
"""

from __future__ import annotations

import os
import re
import select
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CACHE = Path(os.environ.get("PLATFORM_CACHE", Path.home() / ".cache" / "mini-bmc-platform"))
QEMU = Path(os.environ.get("QEMU", CACHE / "qemu" / "bin" / "qemu-system-arm"))
IMAGES = Path(os.environ.get("IMAGES", CACHE / "buildroot-output" / "images"))
BOOT_TIMEOUT = 300  # TCG only (CI runners have no KVM): an emulated boot can take minutes
COMMAND_TIMEOUT = 30
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")  # e.g. BusyBox ls colours


class Console:
    """The guest's serial console on QEMU's stdio: send lines, wait for text."""

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stdin is not None
        assert proc.stdout is not None
        self.proc = proc
        self.stdin = proc.stdin
        self.stdout = proc.stdout
        self.buffer = ""

    def expect(self, pattern: str, timeout: float) -> re.Match[str]:
        """Waits for pattern; consumes the console output up to the end of the match."""
        regex = re.compile(pattern)
        deadline = time.monotonic() + timeout
        while True:
            match = regex.search(self.buffer)
            if match:
                self.buffer = self.buffer[match.end() :]
                return match
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self.proc.poll() is not None:
                tail = self.buffer[-2000:]
                raise AssertionError(f"no {pattern!r} within {timeout}s; console tail:\n{tail}")
            ready, _, _ = select.select([self.stdout], [], [], min(remaining, 1.0))
            if ready:
                self.buffer += os.read(self.stdout.fileno(), 4096).decode(errors="replace")

    def send(self, line: str) -> None:
        self.stdin.write(line.encode() + b"\n")
        self.stdin.flush()

    def run(self, command: str) -> tuple[int, str]:
        """Runs a shell command in the guest; returns (exit status, output).

        The console echoes the command line, sometimes twice (BusyBox's line editor redraws
        it) and wrapped at 80 columns. So the markers are written split by empty quotes: the
        echoed line has BE''GIN, only the shell's output has BEGIN.
        """
        self.buffer = ""
        self.send(f"echo BE''GIN; {command}; echo RC''=$?''END")
        match = self.expect(r"(?s)BEGIN\r?\n(.*?)RC=(\d+)END", COMMAND_TIMEOUT)
        output = ANSI_ESCAPE.sub("", match.group(1)).replace("\r", "")
        return int(match.group(2)), output.strip()


@pytest.fixture(scope="module")
def console() -> Iterator[Console]:
    needed = [QEMU, IMAGES / "zImage", IMAGES / "rootfs.cpio", IMAGES / "mini-bmc-ast2600.dtb"]
    missing = [str(path) for path in needed if not path.exists()]
    if missing:
        pytest.skip(f"platform not built (missing {', '.join(missing)})")
    env = {**os.environ, "QEMU": str(QEMU), "IMAGES": str(IMAGES)}
    proc = subprocess.Popen(
        [ROOT / "platform" / "scripts" / "run_qemu.sh"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
    )
    try:
        guest = Console(proc)
        guest.expect(r"mini-bmc login:", BOOT_TIMEOUT)
        guest.send("root")
        guest.expect(r"# ", COMMAND_TIMEOUT)
        yield guest
    finally:
        proc.kill()
        proc.wait()


def test_the_board_sensor_binds_to_the_lm75_driver(console: Console) -> None:
    # QEMU puts a TMP105 on aspeed.i2c.bus.8 at 0x4d; the DTB has an lm75 node at 0x4d under
    # &i2c8. Device 8-004d bound to lm75 shows QEMU's bus N is Linux's i2c-N, which the
    # MB-PSU100 device and its DT node will rely on.
    status, output = console.run("readlink /sys/bus/i2c/devices/8-004d/driver")
    assert status == 0, output
    assert output.endswith("/lm75")


def test_hwmon_reports_a_temperature(console: Console) -> None:
    # Found by the hwmon name, never by hwmonN: the index depends on probe order.
    status, output = console.run(
        "for d in /sys/class/hwmon/hwmon*; do "
        '[ "$(cat $d/name)" = lm75 ] && cat $d/temp1_input; done'
    )
    assert status == 0, output
    millidegrees = int(output)
    assert -55_000 <= millidegrees <= 125_000  # the TMP105's range


def test_i2c_tools_read_the_sensor(console: Console) -> None:
    # -f: the lm75 driver owns the address; reading the temperature register is harmless.
    status, output = console.run("i2cget -f -y 8 0x4d 0x00 w")
    assert status == 0, output
    assert re.fullmatch(r"0x[0-9a-f]{4}", output)


def test_sensors_lists_the_chip(console: Console) -> None:
    status, output = console.run("sensors lm75-i2c-8-4d")
    assert status == 0, output
    assert "temp1:" in output


def test_the_board_dts_declares_the_psu(console: Console) -> None:
    # The board DTS (br2-external/board/mini-bmc/dts/aspeed/mini-bmc-ast2600.dts) adds psu@58
    # under &i2c8, so Linux creates 8-0058, named after the compatible "mbmc,mb-psu100",
    # whether or not a driver binds to it.
    status, output = console.run("cat /sys/bus/i2c/devices/8-0058/name")
    assert status == 0, output
    assert output == "mb-psu100"


def test_the_psu_answers_on_the_bus(console: Console) -> None:
    # The QEMU device is attached by run_qemu.sh: MFR_ID (0x99) is a block read, so with no
    # driver yet read its first byte, the length of "MBMC". -f: the address belongs to 8-0058.
    status, output = console.run("i2cget -f -y 8 0x58 0x99")
    assert status == 0, output
    assert output == "0x04"


def test_loadable_modules_are_enabled(console: Console) -> None:
    # The kernel config fragment turns CONFIG_MODULES on: /proc/modules exists only then.
    status, output = console.run("test -e /proc/modules")
    assert status == 0, output
