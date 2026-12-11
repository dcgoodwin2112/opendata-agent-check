"""Origin identity, URL validation and the address policy."""

import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import quote, unquote_to_bytes, urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}
_LABEL = re.compile(r"[a-z0-9_]([a-z0-9_\-]{0,61}[a-z0-9_])?\Z")
_NUMERIC_LABEL = re.compile(r"(0x[0-9a-f]*|[0-9]+)\Z")
_FORBIDDEN_URL = re.compile(r"[\x00-\x20\x7f\\]")
# "." and "..", encoded or not, alone or followed by ";parameters" (which some servers drop).
_DOT_SEGMENT = re.compile(r"(\.|%2e){1,2}((;|%3b).*)?\Z", re.I)
_ENCODED_SEPARATOR = re.compile(r"%2f|%5c", re.I)
_SAFE_TARGET = "/%:@!$&'()*+,;=~-._"

# Networks that are never public, whatever a Python version's `is_global` says.
_NON_PUBLIC = tuple(
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
        "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24", "192.88.99.0/24", "192.168.0.0/16",
        "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
        "::/128", "::1/128", "100::/64", "2001:db8::/32", "3fff::/20",
        "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8",
        # Translation and tunnel prefixes carry an IPv4 address inside them and
        # Python versions disagree on whether they are global: refuse them all.
        "64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/23",
    )
)


class UrlError(ValueError):
    """The URL cannot be requested."""


class AddressBlocked(Exception):
    """The address policy refused every route to the host."""


@dataclass(frozen=True)
class Origin:
    """Canonical scheme, host and effective port. One value per HTTP origin."""

    scheme: str
    host: str
    port: int

    @property
    def is_ip(self) -> bool:
        return _as_ip(self.host) is not None

    @property
    def authority(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if self.port == _DEFAULT_PORTS[self.scheme] else f"{host}:{self.port}"

    def __str__(self) -> str:
        return f"{self.scheme}://{self.authority}"


def _as_ip(host: str):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def canonical_host(host: str) -> str:
    host = host.strip().lower()
    if host.endswith("."):
        host = host[:-1]
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        raise UrlError("no host")
    ip = _as_ip(host)
    if ip is not None:
        if ip.version == 6 and ip.scope_id:
            raise UrlError("scoped IPv6 address")
        return str(ip)
    if ":" in host:
        raise UrlError("invalid IPv6 address")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise UrlError("host is not a valid internationalised name") from None
    labels = host.split(".")
    if len(host) > 253 or not all(_LABEL.match(label) for label in labels):
        raise UrlError("invalid host name")
    # A numeric last label that is not a dotted quad ("127.1", "0x7f.0.0.1",
    # "2130706433") is an address in disguise to some resolvers.
    if _NUMERIC_LABEL.match(labels[-1]):
        raise UrlError("ambiguous numeric host")
    return host


_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://")


def other_scheme(url):
    """The scheme of a URL written "scheme://" that is not http or https, lower case; None for any other text.
    Read from the text as written: "host:8080/x", which urlsplit reads as a scheme, is not one, and a URL
    parse_url refuses for its characters has no scheme to name. One too long to be a scheme anyone knows is
    "another scheme"."""
    if not isinstance(url, str) or _FORBIDDEN_URL.search(url):
        return None
    match = _SCHEME.match(url)
    if match is None or match.group(1).lower() in _DEFAULT_PORTS:
        return None
    scheme = match.group(1).lower()
    return scheme if len(scheme) <= 20 else "another scheme"


def parse_url(url: str):
    """Return (Origin, request target). Userinfo and fragment are discarded."""
    if not isinstance(url, str) or _FORBIDDEN_URL.search(url):
        raise UrlError("URL contains white space, a control character or a backslash")
    if other_scheme(url):
        raise UrlError(f"only http and https URLs are requested: this one is {other_scheme(url)}")
    try:
        parts = urlsplit(url)
        port = parts.port
        raw_host = parts.hostname
    except ValueError:
        raise UrlError("URL cannot be parsed") from None
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise UrlError("only http and https URLs are requested; include the scheme, for example https://")
    if not raw_host:
        raise UrlError("no host")
    host = canonical_host(raw_host)
    if port is None:
        port = _DEFAULT_PORTS[scheme]
    if not 0 < port < 65536:
        raise UrlError("invalid port")
    try:
        target = quote(parts.path or "/", safe=_SAFE_TARGET)
        if parts.query:
            target += "?" + quote(parts.query, safe=_SAFE_TARGET + "?")
    except UnicodeError:
        raise UrlError("URL is not valid Unicode") from None
    if not target.startswith("/"):
        raise UrlError("invalid path")
    # Servers resolve "." and ".." segments and many merge "//": robots rules must
    # be matched against the path that will be served, so such a path is not requested.
    segments = target.split("?", 1)[0].split("/")[1:]
    if any(_DOT_SEGMENT.match(segment) for segment in segments) or "" in segments[:-1]:
        raise UrlError("the path holds a dot segment or an empty segment")
    # Some servers also decode an encoded "/" or "\\" before resolving the path.
    if _ENCODED_SEPARATOR.search(target.split("?", 1)[0]):
        raise UrlError("the path holds an encoded path separator")
    return Origin(scheme, host, port), target


def portal_url(url: str):
    """`parse_url` for the address an operator gives for a portal, which holds no query and no credential.
    A query would be sent to the portal, which can repeat it in text this tool writes; a credential is never
    sent. The words of a refusal repeat nothing of the URL. A fragment is discarded, as ever."""
    parsed = parse_url(url)
    if "?" in url.split("#", 1)[0]:
        raise UrlError("the portal URL holds a query: give the portal's address without one. A query is sent to the "
                       "portal, which can repeat it in text this tool writes")
    if "@" in urlsplit(url).netloc:
        raise UrlError("the portal URL holds a user name or password: give the address without one. This tool sends no credential")
    return parsed


def base_path(url: str) -> str:
    """The path a portal is installed under, read from the URL its operator gave: the query and one trailing
    slash dropped, "" for the root of the host. `parse_url` has refused a path with a dot segment, an empty
    segment or an encoded separator, so what is returned can be put before a path as it is."""
    path = parse_url(url)[1].split("?", 1)[0]
    return path[:-1] if path.endswith("/") else path


def under(base: str, target: str):
    """The path of a request target with a base path taken off its front, or None when it is not under it.
    Compared a segment at a time with percent escapes undone, as bytes ("/d%61ta/x" is under "/data";
    "/database" is not, and "/%FE" is not "/%FF"); what is returned is as the target wrote it."""
    path = target.split("?", 1)[0]
    if not base:
        return path
    wanted, got = base.split("/")[1:], path.split("/")[1:]
    if len(got) < len(wanted) or [unquote_to_bytes(part) for part in got[:len(wanted)]] != [unquote_to_bytes(part) for part in wanted]:
        return None
    return "/" + "/".join(got[len(wanted):]) if len(got) > len(wanted) else ""


def parse_origin(value: str) -> Origin:
    """An operator-supplied origin: scheme, host and optional port, nothing else."""
    origin, target = parse_url(value)
    if target != "/" or "@" in value or "#" in value:
        raise UrlError("an origin is a scheme, a host and an optional port")
    return origin


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _never(ip) -> bool:
    return ip.is_multicast or ip.is_unspecified or (ip.version == 4 and int(ip) == 0xFFFFFFFF)


def _carried_ipv4(ip) -> list:
    """IPv4 addresses a translation or tunnel address carries inside it."""
    if ip.version != 6:
        return []
    carried = []
    if ip in _NAT64:
        carried.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    if ip.sixtofour is not None:
        carried.append(ip.sixtofour)
    if ip.teredo is not None:
        carried.extend(ip.teredo)
    return carried


def classify(address) -> str:
    """ "public", "private" (allowed only with --allow-private) or "never"."""
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and ip.ipv4_mapped is not None:
        # An IPv4-mapped address reaches the IPv4 host: judge that.
        ip = ip.ipv4_mapped
    if _never(ip) or any(_never(inner) for inner in _carried_ipv4(ip)):
        return "never"
    if not ip.is_global or ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved:
        return "private"
    if getattr(ip, "is_site_local", False) or any(ip.version == net.version and ip in net for net in _NON_PUBLIC):
        return "private"
    return "public"


def same_server_key(address) -> str:
    """One key for an IPv4 address and its IPv4-mapped IPv6 form: the same server."""
    ip = ipaddress.ip_address(str(address))
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip)


def is_loopback(address) -> bool:
    ip = ipaddress.ip_address(str(address))
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def vet(addresses, allow_private: bool) -> list:
    """Return the addresses if every one is acceptable; otherwise raise.

    One unacceptable candidate refuses the whole answer, so a name that resolves
    to both a public and a private address is never connected to.
    """
    cleaned = []
    for address in addresses:
        try:
            ip = ipaddress.ip_address(str(address))
        except ValueError:
            raise AddressBlocked("the resolver returned something that is not an address") from None
        kind = classify(ip)
        if kind == "never" or (kind == "private" and not allow_private):
            raise AddressBlocked(f"address is not public ({kind})")
        if str(ip) not in cleaned:
            cleaned.append(str(ip))
    if not cleaned:
        raise AddressBlocked("the name did not resolve")
    return cleaned


def system_resolver(host: str, port: int) -> list:
    """Every address the system resolver returns for the host, in order."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def dial(address: str, port: int, timeout: float) -> socket.socket:
    """Open a TCP connection to a numeric address. Never resolves a name."""
    ip = ipaddress.ip_address(address)
    family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect((str(ip), port))
    except BaseException:
        sock.close()
        raise
    return sock
