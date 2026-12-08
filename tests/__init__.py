import atexit
import pathlib
import sys

SRC = pathlib.Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# A guard for the rule above: with no injected resolver or dial, a test can reach
# only this machine. A test that would look up or connect to anything else fails.
import ipaddress as _ipaddress

from opendata_agent_check import netpolicy as _netpolicy

_real_dial = _netpolicy.dial


OUTSIDE_ATTEMPTS = []


def _report_outside_attempts():
    # The fetcher turns a resolver or dial failure into an ordinary outcome, so
    # the guard's own error can be swallowed by a test that expects a failure.
    if OUTSIDE_ATTEMPTS:
        import os
        sys.stderr.write(f"\nFAILED: tests tried to reach past this machine: {OUTSIDE_ATTEMPTS[:5]}\n")
        sys.stderr.flush()
        os._exit(1)


atexit.register(_report_outside_attempts)


def _guarded_resolver(host, port):
    OUTSIDE_ATTEMPTS.append("resolve")
    raise AssertionError("a test tried to resolve a host name with the system resolver")


def _guarded_dial(address, port, timeout):
    if not _ipaddress.ip_address(address).is_loopback:
        OUTSIDE_ATTEMPTS.append("dial")
        raise AssertionError("a test tried to connect to an address that is not loopback")
    return _real_dial(address, port, timeout)


_netpolicy.system_resolver = _guarded_resolver
_netpolicy.dial = _guarded_dial

# The suites written before the stateless generation assert exact request sequences of the handshake. They
# run with the operator's `handshake` setting, which sends no discovery request; `test_mcp_stateless` sets
# `auto` itself and covers the probe and the fallback.
from opendata_agent_check import fetcher as _fetcher  # noqa: E402

_fetcher.MCP_GENERATION = "handshake"
