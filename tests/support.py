"""Loopback test portal and fetcher wiring. No test makes an outside request."""

import http.server
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
from pathlib import Path

from opendata_agent_check.fetcher import Fetcher, Limits

PUBLIC_IP = "93.184.216.34"
SECOND_IP = "93.184.216.35"
TLS_NAMES = ("portal.test", "files.test", "internal.test", "second.test")

_tls_dir = None


def tls_files():
    """A throwaway certificate for the test names, made once per test run."""
    global _tls_dir
    if _tls_dir is None:
        if shutil.which("openssl") is None:
            raise RuntimeError("openssl is needed to make the test certificate")
        _tls_dir = Path(tempfile.mkdtemp(prefix="oac-tls-"))
        san = ",".join(f"DNS:{name}" for name in TLS_NAMES) + ",IP:10.0.0.5,IP:169.254.169.254"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
             "-keyout", str(_tls_dir / "key.pem"), "-out", str(_tls_dir / "cert.pem"),
             "-subj", "/CN=portal.test", "-addext", f"subjectAltName={san}"],
            check=True, capture_output=True,
        )
    return str(_tls_dir / "cert.pem"), str(_tls_dir / "key.pem")


class _Handler(http.server.BaseHTTPRequestHandler):
    def _serve(self):
        portal = self.server.portal
        path = self.path.split("?", 1)[0]
        portal.hits.append((self.command, self.path, {k.lower(): v for k, v in self.headers.items()}))
        route = portal.routes.get(path, (404, {"Content-Type": "text/plain"}, b"not found"))
        if callable(route):
            route(self)
            return
        status, headers, body = route
        self.send_response(status)
        sent = {k.lower() for k in headers}
        for name, value in headers.items():
            self.send_header(name, value)
        if "content-length" not in sent:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_GET = _serve
    do_HEAD = _serve
    do_POST = _serve
    do_DELETE = _serve

    def log_message(self, *args):
        pass


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # failed handshakes and dropped connections are expected in these tests


class Portal:
    """A loopback HTTP or HTTPS server with scripted routes and a hit counter."""

    def __init__(self, tls=True, routes=None):
        self.routes = dict(routes or {})
        self.hits = []
        self.server = _Server(("127.0.0.1", 0), _Handler)
        self.server.portal = self
        if tls:
            cert, key = tls_files()
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def paths(self):
        return [hit[1] for hit in self.hits]

    def count(self, path=None):
        return len(self.hits) if path is None else sum(1 for hit in self.hits if hit[1].split("?", 1)[0] == path)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Wiring:
    """Injected resolver and dial: fake public addresses routed to loopback servers."""

    def __init__(self, names=None, routes=None):
        self.names = dict(names or {})  # host -> list of addresses, or a callable
        self.routes = dict(routes or {})  # address -> loopback port
        self.lookups = []
        self.dials = []
        self.sleeps = []

    def resolver(self, host, port):
        self.lookups.append(host)
        answer = self.names[host]
        return answer(len([h for h in self.lookups if h == host])) if callable(answer) else list(answer)

    def dial(self, address, port, timeout):
        self.dials.append(address)
        if address not in self.routes:
            raise OSError("no route to this address in the test wiring")
        # Not socket.create_connection: it calls getaddrinfo, which tests patch out.
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect(("127.0.0.1", self.routes[address]))
        return sock

    def sleep(self, seconds):
        self.sleeps.append(seconds)


def make_fetcher(portal, wiring=None, url="https://portal.test/", **kwargs):
    """A fetcher for https://portal.test whose connections land on `portal`."""
    wiring = wiring or Wiring()
    wiring.names.setdefault("portal.test", [PUBLIC_IP])
    wiring.routes.setdefault(PUBLIC_IP, portal.port)
    kwargs.setdefault("limits", Limits(hop_timeout=5.0, io_timeout=3.0))
    kwargs.setdefault("ca_file", tls_files()[0])
    fetcher = Fetcher(url, resolver=wiring.resolver, dial=wiring.dial, sleep=wiring.sleep, **kwargs)
    fetcher.wiring = wiring
    return fetcher


def page(body=b"<html><title>ok</title></html>", status=200, content_type="text/html", **headers):
    return (status, {"Content-Type": content_type, **{k.replace("_", "-"): v for k, v in headers.items()}}, body)


def redirect(location, status=302, **headers):
    return (status, {"Location": location, **{k.replace("_", "-"): v for k, v in headers.items()}}, b"")


def responses_made(case) -> list:
    """Every response the fetcher reads from here to the end of the test, held so that none is closed by being let go."""
    from opendata_agent_check import fetcher

    made, real = [], fetcher._Response.__init__

    def init(self, *args, **kwargs):
        made.append(self)
        real(self, *args, **kwargs)

    fetcher._Response.__init__ = init
    case.addCleanup(setattr, fetcher._Response, "__init__", real)
    return made


def closes_what_it_opens(case) -> None:
    """At the end of the test, every response the fetcher read from here on is closed and every connection it
    made holds no socket: by the fetcher's own doing, since each is still held here."""
    from opendata_agent_check import fetcher

    made, opened, real = responses_made(case), [], fetcher._PinnedConnection.__init__

    def init(self, *args, **kwargs):
        opened.append(self)
        real(self, *args, **kwargs)

    def check():
        case.assertEqual(([response.isclosed() for response in made], [connection.sock for connection in opened]),
                         ([True] * len(made), [None] * len(opened)))

    fetcher._PinnedConnection.__init__ = init
    case.addCleanup(setattr, fetcher._PinnedConnection, "__init__", real)
    case.addCleanup(check)  # run first: cleanups run last-added first


ROBOTS_NONE = (404, {"Content-Type": "text/plain"}, b"")
