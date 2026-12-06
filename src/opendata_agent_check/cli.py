"""Command-line entry point."""

import argparse
import math
import os
import ssl
import sys

from . import __version__
from .fetcher import PACING_FLOOR, Fetcher, Limits
from .netpolicy import UrlError
from .redact import Redactor
from .results import OUTPUT_FILES, Results

USAGE_ERROR = ("opendata-agent-check: invalid arguments. Usage: opendata-agent-check check URL [options]. "
               "Run opendata-agent-check check --help for the options.")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse would echo the offending argument, which may be a URL with a credential.
        print(USAGE_ERROR, file=sys.stderr)
        raise SystemExit(2)


def build_parser():
    parser = _Parser(prog="opendata-agent-check", description="Check how well an open data portal serves AI agents.")
    parser.add_argument("--version", action="version", version=f"opendata-agent-check {__version__}")
    commands = parser.add_subparsers(dest="command")
    check = commands.add_parser("check", help="run the checks against one portal")
    check.add_argument("url", help="the portal's home page URL")
    check.add_argument("--out", default="oac-results", help="directory for results.json, requests.jsonl and report.md")
    check.add_argument("--allow-origin", action="append", default=[], metavar="ORIGIN",
                       help="another origin the run may request (scheme://host[:port]); repeatable")
    check.add_argument("--allow-private", action="store_true",
                       help="allow loopback and private addresses and plain http (a local development site)")
    check.add_argument("--max-requests", type=int, default=60, help="request budget per origin (default 60)")
    check.add_argument("--interval", type=float, default=1.0, help="seconds between requests to one origin (default 1)")
    check.add_argument("--vantage", default="unspecified", help="a label for where this run was made from")
    check.add_argument("--ca-file", default=None, help="a PEM file of authorities to trust in addition to the system's")
    return parser


def _preflight(fetcher, results, url) -> None:
    """Phase 0: robots.txt (fetched by the fetcher before anything else) and the target page."""
    home = fetcher.fetch(url, purpose="home", accept="text/html, */*;q=0.1")
    state = fetcher.state_summary().get(str(fetcher.origin), {})
    robots = state.get("robots", "not-fetched")
    robots_seqs = [entry["seq"] for entry in fetcher.log.entries if entry["purpose"] == "robots"]
    if robots == "refused":
        results.add_finding("access.robots", 1, "refused", "The portal refused the request for robots.txt.", requests=robots_seqs)
    elif robots == "unreachable":
        results.add_finding("access.robots", 1, "fail", state.get("stop_detail") or "robots.txt could not be read.",
                            requests=robots_seqs)
    elif robots == "not-fetched":
        results.add_finding("access.robots", 1, "not-tested", "robots.txt was not requested.", reason="blocked")
    else:
        results.add_finding("access.robots", 1, "pass", f"robots.txt was read: {robots}.",
                            evidence={"robots": robots, "group": state.get("robots_group")}, requests=robots_seqs)

    if home.outcome != "fetched":
        results.add_fetch_failure("access.home", 1, home, "The page at the target URL was not read")
        return
    response = home.response
    served = 200 <= response.status < 300
    results.add_finding(
        "access.home", 1, "pass" if served else "fail",
        f"The page at the target URL answered {response.status} to a client that declares itself automated.",
        evidence={
            "status": response.status, "bytes": len(response.body), "truncated": response.truncated,
            "redirects": response.redirects, "final_url": fetcher.redactor.url(response.url),
            "content_type": fetcher.redactor.headers(response.headers).get("content-type"),
        },
        requests=home.seqs,
    )


def main(argv=None) -> int:
    redactor = Redactor()

    def say(text, stream=sys.stdout):
        text = redactor.text(text, limit=1000)
        # Arguments can carry bytes that are not valid text; never fail while reporting.
        print(text.encode("utf-8", "replace").decode("utf-8"), file=stream)

    args = build_parser().parse_args(argv)
    if args.command != "check":
        print(USAGE_ERROR, file=sys.stderr)
        return 2
    try:
        if not 1 <= args.max_requests <= 1000:
            raise UrlError("--max-requests must be between 1 and 1000")
        if not math.isfinite(args.interval) or args.interval < 0 or args.interval > 3600:
            raise UrlError("--interval must be a number of seconds between 0 and 3600")
        if any(os.path.lexists(os.path.join(args.out, name)) for name in OUTPUT_FILES):
            raise UrlError("the output directory already holds results; choose another --out or remove them")
        try:
            fetcher = Fetcher(
                args.url, allow_origins=args.allow_origin, allow_private=args.allow_private,
                limits=Limits(max_requests=args.max_requests, min_interval=args.interval),
                redactor=redactor, ca_file=args.ca_file,
            )
        except (OSError, ssl.SSLError):
            raise UrlError("the --ca-file could not be read as PEM certificates") from None
        # Find an unusable output directory now, not after the requests have been made.
        try:
            os.makedirs(args.out, exist_ok=True)
        except OSError:
            raise UrlError("--out cannot be created as a directory") from None
        if not os.access(args.out, os.W_OK | os.X_OK):
            raise UrlError("--out is not a writable directory")
        results = Results(fetcher, target=args.url, vantage=args.vantage)
        origins = ", ".join(sorted(str(origin) for origin in fetcher.allowed))
        pace = f"{args.interval:g} s" if args.interval >= PACING_FLOOR else (
            f"{args.interval:g} s to a loopback address, {PACING_FLOOR:g} s to any other")
        say(f"Up to {fetcher.upper_bound()} requests to {origins}, at most one every {pace} per origin.")
        _preflight(fetcher, results, args.url)
        document = results.write(args.out)
        for finding in document["findings"]:
            reason = f" ({finding['reason']})" if finding["reason"] else ""
            why = "" if finding["status"] == "pass" else f": {finding['summary']}"
            say(f"{finding['id']}: {finding['status']}{reason}{why}")
        for origin, state in document["origins"].items():
            if state["min_interval_seconds"] is not None and state["min_interval_seconds"] > args.interval:
                say(f"Requests to {origin} were paced at {state['min_interval_seconds']:g} s, not {args.interval:g} s: "
                    "its address is not loopback.")
        say(f"Wrote results.json, requests.jsonl and report.md to {args.out}")
        return 0
    except UrlError as exc:
        say(f"opendata-agent-check: {exc}", sys.stderr)
        return 2
    except KeyboardInterrupt:
        say("opendata-agent-check: interrupted", sys.stderr)
        return 130
    except Exception as exc:  # the last line of defence: never print an unredacted traceback
        say(f"opendata-agent-check: failed: {redactor.exception(exc)}", sys.stderr)
        return 1
