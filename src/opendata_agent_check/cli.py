"""Command-line entry point."""

import argparse
import math
import os
import ssl
import sys

from . import __version__
from . import compare as compare_runs
from . import suggest as suggestions
from . import dcatus, jsonio, tracepage
from .checks.access import WAIVABLE
from .fetcher import PACING_FLOOR, Fetcher, Limits
from . import mcpstdio
from .mcpbroker import MAX_PROFILE_BYTES, SHIPPED, Profile, ProfileError, shipped
from .model import valid_key
from .netpolicy import UrlError, portal_url
from .redact import Redactor
from .results import OUTPUT_FILES, Results, load_schema, tally, validate
from .run import Options, Run
from .sample import DEFAULT_SEED, DEFAULT_SIZE, MAX_DISTRIBUTIONS, MAX_SAMPLE
from .tasks import commands as task_commands
from .tasks import questions as task_questions

MAX_RESULTS_BYTES = 20 * 1024 * 1024

USAGE_ERROR = ("opendata-agent-check: invalid arguments. Usage: opendata-agent-check check URL [options], "
               "opendata-agent-check questions URL [options], opendata-agent-check tasks URL --questions FILE --provider P --model M [options], opendata-agent-check compare RUN_A RUN_B, opendata-agent-check suggest RUN, or opendata-agent-check trace RUN_DIR. Run opendata-agent-check check --help for the options.")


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
    check.add_argument("--platform", choices=("auto", "dkan", "ckan"), default="auto",
                       help="the portal's platform (default: detect it)")
    check.add_argument("--sample", type=int, default=DEFAULT_SIZE, metavar="N",
                       help=f"datasets to look at (default {DEFAULT_SIZE}; 1 to {MAX_SAMPLE})")
    check.add_argument("--seed", default=DEFAULT_SEED, help="text that fixes which datasets are sampled")
    check.add_argument("--same-sample", default=None, metavar="RESULTS_JSON",
                       help="look at the datasets an earlier run sampled (its results.json)")
    check.add_argument("--validate", action="store_true",
                       help="validate the datasets of /data.json against the schema of the DCAT-US version it declares "
                            "(1.1 or 3.0). Needs the validate extra: from a checkout, pip install '.[validate]'")
    check.add_argument("--mcp", default=None, metavar="ENDPOINT",
                       help="an MCP server's Streamable HTTP endpoint: its tools are listed, none is called")
    check.add_argument("--mcp-hide-path", action="store_true",
                       help="keep the MCP endpoint's path out of the results (for an endpoint whose path is a credential)")
    check.add_argument("--mcp-command", default=None, metavar="PROGRAM",
                       help="an MCP server to start and speak to over stdio: a program's name or absolute path. This runs "
                            "local code with your permissions. POSIX only; not with --mcp")
    check.add_argument("--mcp-arg", action="append", default=[], metavar="ARG",
                       help="one argument for --mcp-command, passed as given (repeat; write --mcp-arg=--flag for one that "
                            "starts with a dash). No shell reads it")
    check.add_argument("--mcp-env", action="append", default=[], metavar="NAME",
                       help="the name of one environment variable to pass to --mcp-command (repeat). The program otherwise "
                            "gets PATH, HOME, LANG, LC_ALL, LC_CTYPE, TZ and TMPDIR only")
    check.add_argument("--mcp-generation", default=None, choices=("auto", "handshake", "stateless"),
                       help="which generation of the protocol to speak to the MCP server: auto (default) asks the server "
                            "with one discovery request and falls back to the handshake; handshake (revisions 2025-03-26 "
                            "to 2025-11-25) and stateless (2026-07-28) speak one and never the other")
    check.add_argument("--test-disallowed-api", action="store_true",
                       help="make this run's API requests to the portal though its robots.txt disallows them (the robots.txt CKAN "
                            "ships disallows /api/). For a portal you operate, or with its operator's agreement. The findings about "
                            "robots.txt are unchanged; nothing else it says is waived, and a refusal still ends the run's requests")
    check.add_argument("--profile", default=None, metavar="NAME_OR_FILE",
                       help="a profile paired with the --mcp endpoint or --mcp-command: which of its tools may be called, "
                            "and how. The name of a shipped profile (" + ", ".join(SHIPPED) + "), or a JSON file; a file "
                            "with a shipped profile's name is given as ./NAME")
    check.add_argument("--ca-file", default=None, help="a PEM file of authorities to trust in addition to the system's")
    asked = commands.add_parser("questions", help="write questions about one portal, from its own data")
    asked.add_argument("url", help="the home page URL of the portal to ask about")
    asked.add_argument("--out", default="oac-questions", help="directory for questions.json and requests.jsonl")
    asked.add_argument("--allow-private", action="store_true", help="as for check")
    asked.add_argument("--max-requests", type=int, default=task_commands.QUESTIONS_BUDGET,
                       help=f"request budget (default {task_commands.QUESTIONS_BUDGET}): every table is read whole")
    asked.add_argument("--interval", type=float, default=1.0, help="as for check")
    asked.add_argument("--platform", choices=("auto", "dkan", "ckan"), default="auto", help="as for check")
    asked.add_argument("--sample", type=int, default=DEFAULT_SIZE, metavar="N", help="datasets to draw questions from")
    asked.add_argument("--seed", default=DEFAULT_SEED, help="text that fixes the datasets and the questions chosen")
    asked.add_argument("--per-template", type=int, default=task_questions.PER_TEMPLATE, metavar="N",
                       help=f"questions of each kind (default {task_questions.PER_TEMPLATE}; 1 to 20)")
    asked.add_argument("--ca-file", default=None, help="as for check")
    tasks = commands.add_parser("tasks", help="ask a model a file of questions about one portal, under several conditions")
    tasks.add_argument("url", help="the home page URL of the portal the questions are about")
    tasks.add_argument("--questions", required=True, metavar="FILE", help="a questions.json (from the questions command, or hand-written)")
    tasks.add_argument("--provider", required=True, help="anthropic, openai (any endpoint that speaks its chat API), or scripted")
    tasks.add_argument("--model", required=True, help="the model's name; for --provider scripted, a model script file")
    tasks.add_argument("--base-url", default=None, metavar="URL",
                       help="another address for the provider's API. No key is sent to it unless --model-key-env names one")
    tasks.add_argument("--model-local", action="store_true", help="allow a private or loopback address for the model (a local model)")
    tasks.add_argument("--model-key-env", default=None, metavar="NAME",
                       help="the environment variable that holds the model key (default: the provider's own, for its own address)")
    tasks.add_argument("--judge-model", default=None, metavar="NAME",
                       help="a model, on the same provider, to score answers to hand-written questions of kind text")
    tasks.add_argument("--conditions", default=None,
                       help="which to run, comma-separated (default: alone, fetch and fetch-guided, and mcp when a server is named)")
    tasks.add_argument("--trials", type=int, default=1, metavar="N", help="attempts at each question in each condition (default 1; 1 to 10)")
    tasks.add_argument("--guidance", choices=("adapter", "portal"), default="adapter",
                       help="what fetch-guided is given: this tool's note on the platform's API, or the portal's own description of it")
    tasks.add_argument("--max-tokens", type=int, default=2_000_000, help="the run's token allowance, in and out together")
    tasks.add_argument("--reply-tokens", type=int, default=4096, metavar="N",
                       help="the most tokens one reply of the model may be (default 4096; 256 to 16384)")
    tasks.add_argument("--max-seconds", type=float, default=3600.0, help="the run's time")
    tasks.add_argument("--max-requests", type=int, default=task_commands.TASKS_BUDGET,
                       help=f"portal request budget (default {task_commands.TASKS_BUDGET})")
    tasks.add_argument("--interval", type=float, default=1.0, help="as for check")
    tasks.add_argument("--price-in", type=float, default=None, metavar="PER_MILLION",
                       help="with --price-out: prices per million tokens, for a spend estimate. This tool ships none")
    tasks.add_argument("--price-out", type=float, default=None, metavar="PER_MILLION", help="see --price-in")
    for flag, options in (("--mcp", {"default": None, "metavar": "ENDPOINT"}), ("--mcp-hide-path", {"action": "store_true"}),
                          ("--mcp-command", {"default": None, "metavar": "PROGRAM"}),
                          ("--mcp-arg", {"action": "append", "default": [], "metavar": "ARG"}),
                          ("--mcp-env", {"action": "append", "default": [], "metavar": "NAME"}),
                          ("--mcp-generation", {"default": None, "choices": ("auto", "handshake", "stateless")}),
                          ("--profile", {"default": None, "metavar": "NAME_OR_FILE"}), ("--allow-private", {"action": "store_true"}),
                          ("--platform", {"choices": ("auto", "dkan", "ckan"), "default": "auto"}),
                          ("--ca-file", {"default": None}), ("--vantage", {"default": "unspecified"})):
        tasks.add_argument(flag, help="as for check", **options)
    tasks.add_argument("--mcp-max-calls", type=int, default=task_commands.MCP_CALLS, metavar="N",
                       help=f"the most MCP tool calls the run may make (default {task_commands.MCP_CALLS}; "
                            f"up to {task_commands.MAX_MCP_CALLS})")
    tasks.add_argument("--mcp-max-requests", type=int, default=task_commands.MCP_REQUESTS, metavar="N",
                       help="the most requests written to the MCP server, calls, setup and teardown together "
                            f"(default {task_commands.MCP_REQUESTS}; up to {task_commands.MAX_MCP_REQUESTS})")
    tasks.add_argument("--trace", action="store_true",
                       help="also write trace.jsonl: what the model was shown, what it replied and what its tool calls "
                            "returned, redacted and capped. It holds portal data and model text; without this option "
                            "none of that is written (requests.jsonl holds the addresses a model asked for)")
    tasks.add_argument("--out", default="oac-tasks", help="directory for results.json, requests.jsonl and report.md")
    compare = commands.add_parser("compare", help="compare two runs")
    compare.add_argument("run_a", help="the earlier run: its results.json, or the directory holding it")
    compare.add_argument("run_b", help="the later run")
    compare.add_argument("--common-with", action="append", default=[], metavar="RUN",
                         help="for task runs: count only the question-and-attempt pairs this run completed too (may be repeated, "
                              f"up to {compare_runs.MAX_ALSO} times). It must be comparable with the first run")
    suggest = commands.add_parser("suggest", help="draft robots.txt lines and an llms.txt from a check run, for its operator to edit")
    suggest.add_argument("run", help="a check run: its results.json, or the directory holding it")
    suggest.add_argument("--out", default="oac-suggest", help=f"directory for {suggestions.ROBOTS_DRAFT} and {suggestions.LLMS_DRAFT}")
    suggest.add_argument("--platform", choices=sorted(suggestions.ROUTES),
                         help="the portal's platform, for a run that could not detect it (with --base-path)")
    suggest.add_argument("--base-path", metavar="PATH",
                         help="the path the platform is installed under, / for the root of the host (with --platform)")
    trace = commands.add_parser("trace", help="make one HTML page of a task run's trace (tasks --trace)")
    trace.add_argument("run", help="the directory of a task run made with --trace")
    trace.add_argument("--out", metavar="FILE", help="the page to write (default: trace.html in the run's directory)")
    return parser


def _profile(path):
    """The profile the operator paired with the endpoint: one shipped with this
    tool, when the value is exactly its name, else a file. Nothing of it is echoed."""
    if path in SHIPPED:
        try:
            data = shipped(path)
        except OSError:
            raise UrlError(f"--profile: the shipped profile {path} could not be read from this installation") from None
    else:
        try:
            with open(path, "rb") as handle:
                data = handle.read(MAX_PROFILE_BYTES + 1)
        except OSError:
            raise UrlError("--profile: the file could not be read, and the value is not the name of a shipped profile ("
                           + ", ".join(SHIPPED) + ")") from None
    try:
        return Profile.load(data)
    except ProfileError as exc:
        raise UrlError(f"--profile: {exc}") from None


def likely_requests(datasets: int) -> int:
    """About what a run asks of the portal's origin, where each dataset has one distribution: some twenty requests
    whatever the sample, and for each dataset its metadata, its page, a download and a datastore query or so.
    From runs on DKAN and CKAN portals; an estimate for a warning, not a limit."""
    return 20 + 4 * datasets


SAMPLE_SCHEMAS = ("0.2", "0.3", "0.4", "0.5")  # results a sample can be reused from


def _saved_sample(path) -> tuple:
    """The sample of an earlier run, from its results.json, and the path that run's portal was installed under
    ("" for a file written before that was recorded: such a run was of the root of its host)."""
    if os.path.isdir(path):
        path = os.path.join(path, "results.json")  # the directory a run wrote to, as compare takes it
    try:
        # Read as compare reads a results file: a path that is a pipe with no writer is an error, not a wait.
        document = jsonio.loads(compare_runs.read_file(path, MAX_RESULTS_BYTES), limit=MAX_RESULTS_BYTES)
    except OSError:
        raise UrlError("--same-sample: the file could not be read") from None
    version = document.get("schema_version") if isinstance(document, dict) else None
    if not isinstance(version, str) or version not in SAMPLE_SCHEMAS or validate(document, load_schema(version)):
        raise UrlError("--same-sample: not a results.json of schema version " + " or ".join(SAMPLE_SCHEMAS))
    if document.get("tasks") is not None:
        raise UrlError("--same-sample: that file is a task run's, which samples nothing")
    sample = document["sample"]
    if not sample or not sample["datasets"]:
        raise UrlError("--same-sample: that run sampled no dataset")
    # A dataset whose distributions were never selected (its metadata was not read) is sampled afresh;
    # one that a replay could not read keeps the selection it was asked for, even an empty one.
    entries = [{"key": d["key"], "found": d["found"],
                "distributions": d["distributions"] if d["distributions_recorded"] else None}
               for d in sample["datasets"]]
    if len(entries) > MAX_SAMPLE or any(len(e["distributions"] or ()) > MAX_DISTRIBUTIONS for e in entries):
        raise UrlError("--same-sample: that file names more than a run samples")
    if not all(valid_key(e["key"]) and all(valid_key(k) for k in e["distributions"] or ()) for e in entries):
        raise UrlError("--same-sample: that run's sample holds an identifier this tool will not request")
    return entries, (document["platform"] or {}).get("base_path", "")


def main(argv=None) -> int:
    redactor = Redactor()

    def say(text, stream=sys.stdout):
        text = redactor.text(text, limit=1000)
        # Arguments can carry bytes that are not valid text; never fail while reporting.
        print(text.encode("utf-8", "replace").decode("utf-8"), file=stream)

    args = build_parser().parse_args(argv)
    if args.command == "compare":
        try:
            if len(args.common_with) > compare_runs.MAX_ALSO:
                raise compare_runs.CompareError(f"--common-with may be given at most {compare_runs.MAX_ALSO} times")
            result = compare_runs.compare(compare_runs.load(args.run_a, "the first run"),
                                          compare_runs.load(args.run_b, "the second run"),
                                          also=[compare_runs.load(path, "a run named with --common-with") for path in args.common_with])
        except compare_runs.CompareError as exc:
            say(f"opendata-agent-check: {exc}", sys.stderr)
            return 2
        # Statuses and reasons come from fixed lists (the schema); ids and keys are free text.
        for line in compare_runs.render(result, clean=lambda value: redactor.text(value, limit=140)):
            print(line.encode("utf-8", "replace").decode("utf-8"))
        return 0
    if args.command == "suggest":
        try:
            files, notes = suggestions.drafts(suggestions.read(args.run), args.platform, args.base_path)
            if files:
                suggestions.write(args.out, files)
        except suggestions.SuggestError as exc:
            say(f"opendata-agent-check: {exc}", sys.stderr)
            return 2
        except FileExistsError as exc:
            say(f"opendata-agent-check: {exc}", sys.stderr)
            return 2
        except OSError:
            say("opendata-agent-check: the drafts could not be written", sys.stderr)
            return 2
        for note in notes:  # fixed sentences of this tool
            say(note)
        say(f"Wrote {' and '.join(files)} to {args.out}. They are drafts: read and edit them before anything is published."
            if files else "Nothing was drafted.")
        return 0
    if args.command == "trace":
        out = args.out or os.path.join(args.run, tracepage.PAGE)
        try:
            page = tracepage.render(tracepage.read(args.run))
            tracepage.write(out, page)
        except tracepage.TraceError as exc:
            say(f"opendata-agent-check: {exc}", sys.stderr)
            return 2
        except FileExistsError:
            say("opendata-agent-check: the page's file is already there; choose another --out or remove it", sys.stderr)
            return 2
        except OSError:
            say("opendata-agent-check: the page could not be written", sys.stderr)
            return 2
        except Exception:  # files someone handed over: whatever else they hold, no traceback and no page
            say("opendata-agent-check: the run's files are not ones a page can be made of", sys.stderr)
            return 2
        say(f"Wrote {out}. It holds portal data and model text: share it as you would the data.")
        return 0
    if args.command not in ("check", "questions", "tasks"):
        print(USAGE_ERROR, file=sys.stderr)
        return 2
    try:
        portal_url(args.url)  # before a file is opened or a variable read: a URL that is refused costs nothing
        if args.command == "questions":
            return task_commands.questions(args, say, redactor)
        if args.command == "tasks":
            return task_commands.tasks(args, say, redactor, _profile)
        if not 1 <= args.max_requests <= 1000:
            raise UrlError("--max-requests must be between 1 and 1000")
        if not math.isfinite(args.interval) or args.interval < 0 or args.interval > 3600:
            raise UrlError("--interval must be a number of seconds between 0 and 3600")
        if not 1 <= args.sample <= MAX_SAMPLE:
            raise UrlError(f"--sample must be between 1 and {MAX_SAMPLE}")
        if not 0 < len(args.seed) <= 100:
            raise UrlError("--seed must be 1 to 100 characters")
        if args.validate:
            try:
                dcatus.library()
            except dcatus.Unavailable as error:
                raise UrlError(str(error)) from None
        if args.mcp_hide_path and args.mcp is None:
            raise UrlError("--mcp-hide-path needs --mcp")
        if args.mcp is not None and args.mcp_command is not None:
            raise UrlError("--mcp and --mcp-command exclude each other: one MCP server is checked in a run")
        if (args.mcp_arg or args.mcp_env) and args.mcp_command is None:
            raise UrlError("--mcp-arg and --mcp-env need --mcp-command")
        if args.profile is not None and args.mcp is None and args.mcp_command is None:
            raise UrlError("--profile needs --mcp or --mcp-command: a profile is paired with one server")
        command = None
        if args.mcp_command is not None:
            try:
                command = mcpstdio.command(args.mcp_command, args.mcp_arg, args.mcp_env)
            except mcpstdio.CommandError as error:
                raise UrlError(str(error)) from None
        profile = _profile(args.profile) if args.profile is not None else None
        saved, saved_base_path = _saved_sample(args.same_sample) if args.same_sample else (None, "")
        if any(os.path.lexists(os.path.join(args.out, name)) for name in OUTPUT_FILES):
            raise UrlError("the output directory already holds results; choose another --out or remove them")
        try:
            fetcher = Fetcher(
                args.url, allow_origins=args.allow_origin, allow_private=args.allow_private,
                limits=Limits(max_requests=args.max_requests, min_interval=args.interval),
                redactor=redactor, ca_file=args.ca_file, mcp_endpoint=args.mcp, mcp_hide_path=args.mcp_hide_path, mcp_profile=profile,
                mcp_command=command, mcp_generation=args.mcp_generation,
                robots_waived=WAIVABLE if args.test_disallowed_api else (),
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
        if args.mcp is not None:
            origins += f", and to the MCP endpoint on {fetcher.mcp_identity()['origin']}"
        if command is not None:
            origins += ", and one local program started as an MCP server"
        pace = f"{args.interval:g} s" if args.interval >= PACING_FLOOR else (
            f"{args.interval:g} s to a loopback address, {PACING_FLOOR:g} s to any other")
        say(f"Up to {fetcher.upper_bound()} requests to {origins}, at most one every {pace} per origin.")
        if args.test_disallowed_api:
            say("robots.txt will not stop this run's API requests to the portal (--test-disallowed-api). Use it on a portal "
                "you operate, or with its operator's agreement.")
        datasets = len(saved) if saved is not None else args.sample
        if likely_requests(datasets) > args.max_requests:
            say(f"A sample of {datasets} datasets usually needs about {likely_requests(datasets)} requests to the portal, and more "
                f"where datasets have several distributions. --max-requests is {args.max_requests}: checks may go untested. "
                + ("Raise --max-requests or lower --sample." if saved is None and likely_requests(1) <= args.max_requests
                   else "Raise --max-requests."))
        sys.stdout.flush()  # what the run will ask is read before it asks, through a pipe too
        Run(fetcher, results, args.url, Options(platform=args.platform, sample_size=args.sample, seed=args.seed,
                                                saved_sample=saved, saved_base_path=saved_base_path,
                                                validate=args.validate)).run()
        document = results.write(args.out)
        # By layer, as report.md has them: access.robots-api is judged last and reads with the other access lines.
        for finding in sorted(document["findings"], key=lambda finding: finding["layer"]):
            reason = f" ({finding['reason']})" if finding["reason"] else ""
            why = "" if finding["status"] == "pass" else f": {finding['summary']}"
            say(f"{finding['id']}: {finding['status']}{reason}{why}")
        say(tally(document))
        for origin, state in document["origins"].items():
            if state["min_interval_seconds"] is not None and state["min_interval_seconds"] > args.interval:
                asked = state.get("crawl_delay_seconds")
                why = ("its robots.txt asks for a crawl delay" if asked is not None and asked >= state["min_interval_seconds"]
                       or asked is not None and state["min_interval_seconds"] > PACING_FLOOR else "its address is not loopback")
                say(f"Requests to {origin} were paced at {state['min_interval_seconds']:g} s, not {args.interval:g} s: {why}.")
        if document["run"]["requests_sent"] == 0:
            say("Nothing was requested: see the access.home line above for the reason.")
        if saved is not None and (args.seed != DEFAULT_SEED or args.sample != DEFAULT_SIZE):
            say("--seed and --sample were ignored: --same-sample fixes the sample.")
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
