#!/usr/bin/env python3
"""Set or read an MB-PSU100 reading in a running QEMU over QMP.
property: temperature, hotspot, vin, vout, iout
value: value for certain property
socket: the address for socket
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys

PSU = "/machine/peripheral/psu0"
PROPERTIES = {"temperature", "hotspot", "vin", "vout", "iout"}
DEFAULT_SOCKET = os.path.expanduser("~/.cache/mini-bmc-platform/qmp.sock")


class QMPInject:
    def __init__(self, path: str, timeout: float = 2.0) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.reader = self.sock.makefile("rb")

        greeting = self.read_line()
        if "QMP" not in greeting:
            raise ConnectionError(f"not a QMP Socket: {greeting}")
        self.execute("qmp_capabilities")

    def send_raw(self, data: bytes) -> None:
        self.sock.sendall(data)

    def read_line(self) -> dict:
        line = self.reader.readline()
        if not line:
            raise ConnectionError("QMP closed the connection")
        assert line.endswith(b"\n")
        return json.loads(line)

    def call(self, **request: object) -> object:
        self.send_raw(json.dumps(request).encode() + b"\n")
        while True:
            line = self.read_line()
            if "error" in line:
                raise RuntimeError(line["error"]["desc"])
            if "return" in line:
                return line["return"]

    def close(self) -> None:
        self.reader.close()
        self.sock.close()

    def execute(self, command: str, **arguments) -> object:
        data = {"execute": command, "arguments": arguments}
        return self.call(**data)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("property", choices=sorted(PROPERTIES))
    parser.add_argument(
        "value",
        type=int,
        nargs="?",
        help="in thousandths: 110000 is 110 °C; omit to print the current one",
    )
    parser.add_argument(
        "--socket",
        default=os.environ.get("QMP_SOCKET", DEFAULT_SOCKET),
        help="QMP socket of the QEMU to talk to "
        "(default: $QMP_SOCKET or ~/.cache/mini-bmc-platform/qmp.sock)",
    )
    args = parser.parse_args()
    try:
        qmp = QMPInject(args.socket)
        try:
            if args.value is None:
                result = qmp.execute("qom-get", path=PSU, property=args.property)
                print(result)
            else:
                qmp.execute("qom-set", path=PSU, property=args.property, value=args.value)
        finally:
            qmp.close()
    except (OSError, RuntimeError) as error:
        sys.exit(f"qmp_inject: {error}")


if __name__ == "__main__":
    main()
