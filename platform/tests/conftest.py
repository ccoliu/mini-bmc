"""Fixtures for the platform tests: one guest boot per test module."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from guest import Console, QMPInject, boot


@pytest.fixture(scope="module")
def qmp_socket(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("qmp") / "qmp.sock"


@pytest.fixture(scope="module")
def console(qmp_socket: Path) -> Iterator[Console]:
    with boot(qmp_socket) as guest:
        yield guest


@pytest.fixture(scope="module")
def qmp(console: Console, qmp_socket: Path) -> Iterator[QMPInject]:
    # Depends on console: the socket exists only once QEMU is running.
    client = QMPInject(str(qmp_socket))
    yield client
    client.close()
