"""The guest under test, shared by the tests here: boots run_qemu.sh, drives its serial console.

Re-exports QMPInject from platform/scripts/qmp_inject.py: the tests set the MB-PSU100's
readings the way a person does.
"""

from __future__ import annotations

import os
import re
import select
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NoReturn

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "platform" / "scripts"))
from qmp_inject import QMPInject  # noqa: E402 - a script, not a package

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


NEEDED = [QEMU, IMAGES / "zImage", IMAGES / "rootfs.cpio", IMAGES / "mini-bmc-ast2600.dtb"]


def skip_or_fail(reason: str) -> NoReturn:
    """Skips on a machine without the platform builds; fails where they must be there (CI).

    A skip counts as green, so in CI a broken cache would look like a pass.
    """
    if os.environ.get("PLATFORM_REQUIRED"):
        pytest.fail(f"PLATFORM_REQUIRED is set, but {reason}")
    pytest.skip(reason)


@contextmanager
def boot(qmp_socket: Path, sensord_port: int) -> Iterator[Console]:
    """Boots the guest, logs in as root.

    The QMP socket is where qmp_inject.py reaches QEMU; sensord_port, on 127.0.0.1, is forwarded
    to the guest's sensord bridge.
    """
    missing = [str(path) for path in NEEDED if not path.exists()]
    if missing:
        skip_or_fail(f"platform not built (missing {', '.join(missing)})")
    env = {
        **os.environ,
        "QEMU": str(QEMU),
        "IMAGES": str(IMAGES),
        "QMP_SOCKET": str(qmp_socket),
        "SENSORD_PORT": str(sensord_port),
    }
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
        guest.run("dmesg -n 1")  # keep kernel messages off the console the tests parse
        yield guest
    finally:
        proc.kill()
        proc.wait()


__all__ = ["BOOT_TIMEOUT", "COMMAND_TIMEOUT", "Console", "QMPInject", "boot", "skip_or_fail"]
