"""Shared fixtures for the Phase 8 security tests (PHASE_8_PLAN §9, S10b).

``block_network`` replaces Python's socket connection entry points with a guard that refuses any
non-loopback destination and records the attempt (address family and port only, never a host
name taken from data). Loopback stays allowed, so a local test database still works.

**Claim limit:** this blocks connections made through Python's ``socket`` module in this process.
It does not see native code that opens sockets without Python, child processes, or DNS done by
the OS on a library's behalf. It is evidence for the exercised paths on this machine, not OS-level
isolation (docs/SECURITY.md).
"""

from tests.security.netguard import NetworkLog, block_network  # noqa: F401 (fixture)
