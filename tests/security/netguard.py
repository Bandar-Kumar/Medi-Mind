"""The socket guard used by ``block_network`` (tests/security/conftest.py). See its docstring.

A plain module (not the conftest) so tests and the fixture share one ``NetworkBlockedError``.
"""

import ipaddress
import socket
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest


class NetworkBlockedError(ConnectionError):
    """A non-loopback connection attempt was refused by the test guard."""


@dataclass
class NetworkLog:
    attempts: list[tuple[str, object]] = field(default_factory=list)


def _is_loopback(host: object) -> bool:
    if not isinstance(host, str):
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _host_of(address: object) -> object:
    return address[0] if isinstance(address, tuple) and address else address


@pytest.fixture
def block_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[NetworkLog]:
    log = NetworkLog()
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_connection = socket.create_connection

    def guard(address: object) -> None:
        host = _host_of(address)
        if not _is_loopback(host):
            port = address[1] if isinstance(address, tuple) and len(address) > 1 else None
            log.attempts.append(("non_loopback", port))
            raise NetworkBlockedError("non-loopback connection blocked by the test guard")

    def connect(self: socket.socket, address: object) -> None:
        guard(address)
        return real_connect(self, address)

    def connect_ex(self: socket.socket, address: object) -> int:
        guard(address)
        return real_connect_ex(self, address)

    def create_connection(address: object, *args: object, **kwargs: object) -> socket.socket:
        guard(address)
        return real_create_connection(address, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    yield log
