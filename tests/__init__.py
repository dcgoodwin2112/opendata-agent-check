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


def _guarded_resolver(host, port):
    raise AssertionError("a test tried to resolve a host name with the system resolver")


def _guarded_dial(address, port, timeout):
    if not _ipaddress.ip_address(address).is_loopback:
        raise AssertionError("a test tried to connect to an address that is not loopback")
    return _real_dial(address, port, timeout)


_netpolicy.system_resolver = _guarded_resolver
_netpolicy.dial = _guarded_dial
