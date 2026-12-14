"""The task test's commands. Arguments are checked before anything is requested."""

import hashlib
import math
import os
import sys
from dataclasses import asdict
from datetime import datetime, timezone

from .. import __version__
from .. import jsonio, mcpstdio
from ..fetcher import PACING_FLOOR, Fetcher, Limits, McpLimits, ModelLimits
from ..mcpbroker import FORMAT as PROFILE_FORMAT
from ..netpolicy import UrlError
from ..redact import MARK
from ..results import OUTPUT_FILES, TRACE_FAILED, TRACE_FILE, TRACE_PAGE, TRACE_WRITTEN, Results
from ..run import Options, Run
from ..sample import MAX_SAMPLE
from . import providers, questions as q, record
from .runner import CONDITIONS, MAX_TRIALS, Options as TaskOptions, TaskRun
from .trace import Trace
from .solver import Limits as TrialLimits
from .scripted import MAX_BYTES as SCRIPT_BYTES, ScriptError, Scripted

QUESTION_FILES = ("questions.json", "requests.jsonl")
QUESTIONS_BUDGET = 120
TASKS_BUDGET = 240  # portal requests: admission reads each table a question rests on, then the fetch conditions' own
MAX_MCP_CALLS, MAX_MCP_REQUESTS = 1000, 1200  # the most --mcp-max-calls and --mcp-max-requests may ask for
MCP_CALLS, MCP_REQUESTS = 120, 160  # a task run's caps on tool calls and on everything written to the server
PROVIDERS = ("anthropic", "openai", "scripted")
PLATFORMS = ("dkan", "ckan")
MAX_ATTEMPTS = 10
MIN_TOKENS = 10_000  # of a run's allowance, whatever one reply may be: under it little can be asked at all
REPLY_TOKENS = (256, 16384)  # of --reply-tokens. More is seldom made within one request's time
ROOM = MIN_TOKENS - TrialLimits().max_tokens  # of a run's allowance beside one reply: the least a request's input is counted as


def _portal(args, redactor, files):
    """The fetcher for a command's portal, its options checked and its output directory ready."""
    if not 1 <= args.max_requests <= 1000:
        raise UrlError("--max-requests must be between 1 and 1000")
    if not math.isfinite(args.interval) or args.interval < 0 or args.interval > 3600:
        raise UrlError("--interval must be a number of seconds between 0 and 3600")
    if not 1 <= args.sample <= MAX_SAMPLE:
        raise UrlError(f"--sample must be between 1 and {MAX_SAMPLE}")
    if not 0 < len(args.seed) <= 100:
        raise UrlError("--seed must be 1 to 100 characters")
    if any(os.path.lexists(os.path.join(args.out, name)) for name in files):
        raise UrlError("the output directory already holds these files; choose another --out or remove them")
    try:
        fetcher = Fetcher(args.url, allow_private=args.allow_private, redactor=redactor, ca_file=args.ca_file,
                          limits=Limits(max_requests=args.max_requests, min_interval=args.interval))
    except OSError:  # ssl.SSLError is one
        raise UrlError("the --ca-file could not be read as PEM certificates") from None
    try:
        os.makedirs(args.out, exist_ok=True)
    except OSError:
        raise UrlError("--out cannot be created as a directory") from None
    if not os.access(args.out, os.W_OK | os.X_OK):
        raise UrlError("--out is not a writable directory")
    return fetcher


def questions(args, say, redactor) -> int:
    """Write questions.json for one portal, from its own data."""
    if not 1 <= args.per_template <= 20:
        raise UrlError("--per-template must be between 1 and 20")
    fetcher = _portal(args, redactor, QUESTION_FILES)
    say(f"Up to {fetcher.upper_bound()} requests to {fetcher.origin}.")
    run = Run(fetcher, Results(fetcher, target=args.url), args.url,
              Options(platform=args.platform, sample_size=args.sample, seed=args.seed))
    run.prepare()
    made, skipped, platform, base_path = [], [], None, ""
    if run.adapter is not None:
        platform, base_path = run.adapter.platform, run.adapter.written_path  # as it may be written, or the mark
        made, skipped = q.generate(q.Source(run.adapter), run.sampled, redactor, seed=args.seed,
                                   per_template=args.per_template)
    contents = {
        "questions.json": q.dump(made, skipped, origin=str(fetcher.origin), platform=platform, seed=args.seed, base_path=base_path,
                                 generated=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), version=__version__),
        "requests.jsonl": fetcher.log.dumps(),
    }
    written = []
    try:
        for name in QUESTION_FILES:
            # "x": never over a file that is there, never through a link someone left.
            with open(os.path.join(args.out, name), "x", encoding="utf-8") as handle:
                written.append(name)
                handle.write(contents[name])
    except BaseException:
        for name in written:  # both files or neither: a retry is not then refused for the half that was left
            try:
                os.unlink(os.path.join(args.out, name))
            except OSError:
                pass
        raise
    if run.adapter is None:
        say("No supported platform was detected, so no question was written.")
    say("Questions written: " + ", ".join(
        f"{sum(1 for question in made if question.template == template)} {template}" for template in q.GENERATED) + ".")
    reasons = {}
    for entry in skipped:
        reasons[entry["reason"]] = reasons.get(entry["reason"], 0) + 1
    if reasons:
        say("Not made a question, by reason: " + ", ".join(f"{reason} {count}" for reason, count in sorted(reasons.items())))
    say(f"Wrote questions.json and requests.jsonl to {args.out}")
    return 0 if made else 1


def _read(path, limit, what):
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
    except OSError:
        raise UrlError(f"{what}: the file could not be read") from None
    if len(data) > limit:
        raise UrlError(f"{what}: the file is larger than this tool reads")
    return data


def tasks(args, say, redactor, load_profile, environ=None) -> int:
    """Ask a model the questions of a file about one portal, under each condition, and write what happened."""
    environ = os.environ if environ is None else environ
    # 1. Arguments. Nothing is requested, read from the environment or started until all of them stand.
    if not 1 <= args.max_requests <= 1000:
        raise UrlError("--max-requests must be between 1 and 1000")
    if not math.isfinite(args.interval) or args.interval < 0 or args.interval > 3600:
        raise UrlError("--interval must be a number of seconds between 0 and 3600")
    if not 1 <= args.mcp_max_calls <= MAX_MCP_CALLS:
        raise UrlError(f"--mcp-max-calls must be between 1 and {MAX_MCP_CALLS}")
    if not 1 <= args.mcp_max_requests <= MAX_MCP_REQUESTS:
        raise UrlError(f"--mcp-max-requests must be between 1 and {MAX_MCP_REQUESTS}")
    if (args.mcp is not None or args.mcp_command is not None) and args.mcp_max_calls > args.mcp_max_requests:
        # Every call is a request: such a bound could not be reached. (Setup and teardown are requests too, a few:
        # a call cap equal to the request cap is allowed, and the request cap is then the one that ends the condition.)
        raise UrlError("--mcp-max-calls must not be more than --mcp-max-requests (raise --mcp-max-requests with it)")
    # Asked for by name, or all that can run: the fourth needs a server to have been named.
    served = args.mcp is not None or args.mcp_command is not None
    conditions = tuple(args.conditions.split(",")) if args.conditions is not None else tuple(
        name for name in CONDITIONS if name != "mcp" or served)
    if len(set(conditions)) != len(conditions) or not set(conditions) <= set(CONDITIONS):
        raise UrlError("--conditions is a comma-separated list of " + ", ".join(CONDITIONS) + ", each once")
    if not 1 <= args.trials <= MAX_ATTEMPTS:
        raise UrlError(f"--trials must be between 1 and {MAX_ATTEMPTS}")
    if not MIN_TOKENS <= args.max_tokens <= 1_000_000_000:
        raise UrlError(f"--max-tokens must be between {MIN_TOKENS} and 1000000000")
    if not REPLY_TOKENS[0] <= args.reply_tokens <= REPLY_TOKENS[1]:
        raise UrlError(f"--reply-tokens must be between {REPLY_TOKENS[0]} and {REPLY_TOKENS[1]}")
    if args.max_tokens < args.reply_tokens + ROOM:
        # The least that leaves room for one request; what a request is shown can need more.
        raise UrlError(f"--max-tokens must be at least {args.reply_tokens + ROOM} with --reply-tokens {args.reply_tokens}")
    if not math.isfinite(args.max_seconds) or not 1 <= args.max_seconds <= 86400:
        raise UrlError("--max-seconds must be between 1 and 86400")
    prices = (args.price_in, args.price_out)
    if (prices[0] is None) != (prices[1] is None) or any(
            price is not None and (not math.isfinite(price) or price < 0) for price in prices):
        raise UrlError("--price-in and --price-out are given together, each a number that is not negative")
    if args.provider not in PROVIDERS or not args.model:
        raise UrlError("--provider is one of " + ", ".join(PROVIDERS) + ", and --model names the model (for scripted, a script file)")
    scripted = args.provider == "scripted"
    if scripted and (args.base_url is not None or args.model_key_env is not None or args.model_local or args.judge_model is not None):
        raise UrlError("a scripted model takes no --base-url, --model-key-env, --model-local or --judge-model")
    if args.mcp_hide_path and args.mcp is None:
        raise UrlError("--mcp-hide-path needs --mcp")
    if args.mcp is not None and args.mcp_command is not None:
        raise UrlError("--mcp and --mcp-command exclude each other: one MCP server is used in a run")
    if (args.mcp_arg or args.mcp_env) and args.mcp_command is None:
        raise UrlError("--mcp-arg and --mcp-env need --mcp-command")
    if args.profile is not None and args.mcp is None and args.mcp_command is None:
        raise UrlError("--profile needs --mcp or --mcp-command: a profile is paired with one server")
    # 2. The files the operator named.
    data = _read(args.questions, q.MAX_FILE_BYTES, "--questions")
    document = jsonio.as_dict(jsonio.loads(data, limit=q.MAX_FILE_BYTES, exact=True))
    entries = document.get("questions")
    if document.get("format") != q.FORMAT or not isinstance(entries, list):
        raise UrlError("--questions: not a questions file of format " + q.FORMAT)
    if len(entries) * len(conditions) * args.trials > MAX_TRIALS:
        raise UrlError(f"questions x conditions x --trials is more than {MAX_TRIALS} trials: ask fewer, or in fewer conditions")
    script = _read(args.model, SCRIPT_BYTES, "--model") if scripted else None
    profile = load_profile(args.profile) if args.profile is not None else None
    # 3. The key, and where it may not go.
    key, target = None, None
    if not scripted:
        key = providers.credential(args.provider, args.base_url, environ, args.model_key_env)
        if key is not None:
            redactor.register_secret(key)
        target = providers.target(args.provider, key, args.base_url, local=args.model_local)
    command = None
    if args.mcp_command is not None:
        try:
            command = mcpstdio.command(args.mcp_command, args.mcp_arg, args.mcp_env, environ=environ)
        except mcpstdio.CommandError as error:
            raise UrlError(str(error)) from None
        if key is not None and any(key in value for value in command.env.values()):
            # Under whatever name: a program started as an MCP server is not given the key to the model.
            raise UrlError("--mcp-command: the program's environment would hold the model key; it is not started")
        if key is not None and any(key in part for part in command.argv):
            raise UrlError("--mcp-command: the program's arguments would hold the model key; it is not started")
    if any(os.path.lexists(os.path.join(args.out, name)) for name in (*OUTPUT_FILES, TRACE_FILE, TRACE_PAGE)):
        raise UrlError("the output directory already holds results; choose another --out or remove them")
    # The model path's cap is the bound that is printed: every turn of every trial with its retries, and a
    # judge's request for each trial where one is named. Not a smaller number that would end a run the bound allows.
    scheduled = len(entries) * len(conditions) * args.trials
    most = scheduled * (TrialLimits().turns + (1 if args.judge_model is not None else 0)) * (1 + providers.RETRIES)
    model_limits = None if scripted else ModelLimits(max_requests=most, max_connects=2 * most)
    try:
        fetcher = Fetcher(
            args.url, allow_private=args.allow_private, redactor=redactor, ca_file=args.ca_file,
            limits=Limits(max_requests=args.max_requests, min_interval=args.interval),
            mcp_endpoint=args.mcp, mcp_hide_path=args.mcp_hide_path, mcp_profile=profile, mcp_command=command,
            mcp_generation=args.mcp_generation, mcp_max_calls=args.mcp_max_calls,
            # A session lasts as long as the run may: the run's own end is what stops it.
            # Connections and inbound messages follow the request cap, as they always have: twice and four times it.
            mcp_limits=McpLimits(max_requests=args.mcp_max_requests, max_connects=2 * args.mcp_max_requests,
                                 max_messages=4 * args.mcp_max_requests,
                                 session_seconds=args.max_seconds),
            model=target, model_limits=model_limits)
    except OSError:  # ssl.SSLError is one
        raise UrlError("the --ca-file could not be read as PEM certificates") from None
    # 4. The questions file against the portal named, as far as that can be said before asking the portal.
    portal = jsonio.as_dict(document.get("portal"))
    if portal.get("platform") not in PLATFORMS:
        raise UrlError("--questions: the file names no platform this tool knows")
    if portal.get("origin") != str(fetcher.origin) or (args.platform != "auto" and portal.get("platform") != args.platform):
        raise UrlError("--questions: the file was made for another portal or platform")
    try:
        # Read whole, as the file of the platform it says it is for: a file that is not sound asks nothing of the portal.
        questions = q.load(data, origin=str(fetcher.origin), platform=portal.get("platform"), redactor=redactor)
    except q.QuestionsError as error:
        raise UrlError(f"--questions: {error}") from None
    try:
        if scripted:
            model, judge = Scripted.load(script), None
            # A script names questions by the `id` the files give; a hand-written question is told to a model
            # by another name, one that does not depend on its answer.
            told = [question.ask_id for question in questions]
            twice = {question.id for question in questions if told.count(question.ask_id) > 1}
            if model.named() & twice:
                # Two hand-written questions with the same words are one question to a model: steps for one
                # would be used for both.
                raise UrlError("--model: the script has steps for a question that another question repeats word for word")
            if model.named() - {question.id for question in questions}:
                # By the `id` the files give and no other name, the one a model is told included.
                raise UrlError("--model: the script has steps for a question the questions file does not hold")
            model.rename({question.id: question.ask_id for question in questions})
            if model.conditions() - set(CONDITIONS):
                raise UrlError("--model: the script has steps for a condition that is not one of " + ", ".join(CONDITIONS))
        else:
            channel = fetcher.model_channel()
            maker = providers.Anthropic if args.provider == "anthropic" else providers.OpenAICompatible
            model = maker(channel, args.model)
            judge = maker(channel, args.judge_model) if args.judge_model is not None else None
    except ScriptError as error:
        raise UrlError(f"--model: {error}") from None
    try:
        os.makedirs(args.out, exist_ok=True)
    except OSError:
        raise UrlError("--out cannot be created as a directory") from None
    if not os.access(args.out, os.W_OK | os.X_OK):
        raise UrlError("--out is not a writable directory")
    # 5. The portal: robots.txt, the home page, the platform. No sample: admission reads what the questions name.
    pace = f"{args.interval:g} s" if args.interval >= PACING_FLOOR else (
        f"{args.interval:g} s to a loopback address, {PACING_FLOOR:g} s to any other")
    say(f"Up to {args.max_requests} portal requests to {fetcher.origin}, at most one every {pace}. "
        "Requests to an MCP server, on that origin or another, are counted apart.")
    sys.stdout.flush()
    results = Results(fetcher, target=args.url, vantage=args.vantage)
    run = Run(fetcher, results, args.url, Options(platform=args.platform))
    # The run's time starts here, before the portal is asked anything: its pace is the portal's to set, and
    # what it takes of the time is the run's.
    until = fetcher._monotonic() + args.max_seconds
    fetcher.run_until = until
    run.prepare(sample=False)
    stopped = None
    if run.adapter is None:
        # Why the platform was not read. Where the portal stopped the run, or the run's own limits did, that is
        # a run to record, with nothing asked. Where the portal simply is not one this tool knows, it is the
        # operator's address that is wrong.
        outcomes = {entry.get("outcome") for entry in fetcher.log.entries}
        states = {state["stopped"] for state in fetcher.state_summary().values()}
        stopped = ("time" if "deadline" in outcomes else "budget" if "budget" in outcomes else
                   "refused" if "refused-earlier" in states else None)
        if stopped is None and (states - {None} or "robots-disallowed" in outcomes):
            # Not a refusal met by asking: the address did not answer, is one this tool does not request, or
            # its robots.txt keeps this client from the pages that say what the portal is.
            raise UrlError("the portal could not be asked (its robots.txt was not read or keeps this client out, or its "
                           "address is not one this tool requests): no question can be asked of it")
        if stopped is None:
            raise UrlError("no supported platform was detected at that address: no question can be asked of it")
    elif (run.adapter.platform != portal.get("platform") or run.adapter.written_path != portal.get("base_path", "")
          or run.adapter.written_path == MARK):
        # Before a question is admitted or a model asked: the same identifiers under another path of the host
        # are another installation's.
        raise UrlError("--questions: the questions file was made for another portal or platform")
    # 6. The bounds, said before a model or a server is asked anything.
    # Kept only when asked for: the one output of a task run that holds what was said.
    trace = Trace(redactor, fetcher.log) if getattr(args, "trace", False) else None
    task = TaskRun(run, model, questions, TaskOptions(conditions=conditions, attempts=args.trials, guidance=args.guidance,
                                                      max_tokens=args.max_tokens, max_seconds=args.max_seconds,
                                                      trial=TrialLimits(max_tokens=args.reply_tokens)), judge=judge,
                   until=until, stopped=stopped, trace=trace)
    bounds = task.bounds()
    said = (f"Up to {bounds['trials']} trials ({bounds['questions']} questions, {bounds['conditions']} conditions, "
            f"{bounds['attempts']} attempt(s)); up to {bounds['model_requests']} "
            f"{'scripted completions' if scripted else 'model requests'}; {bounds['tokens_allowance']} tokens allowed "
            f"(the last request may pass it), at most {args.reply_tokens} a reply; {bounds['seconds']:g} s; {bounds['portal_requests']} portal requests left; "
            f"up to {bounds['mcp_calls']} MCP tool calls in "
            f"{bounds['mcp_requests']} MCP requests (and at most twice that many connections and four times that many messages from the server).")
    if prices[0] is not None:
        said += (f" Estimated spend, not a ceiling: at most about {bounds['tokens_allowance'] * max(prices) / 1_000_000:.2f} "
                 "at the dearer of the two prices given, plus one request's excess.")
    say(said)
    sys.stdout.flush()
    # 7. The run, and its record.
    result = task.go()
    grant = fetcher.mcp_grant_summary()
    # A profile's name and version are its author's words: written only as plain words that hold no secret.
    # Not a secret the redactor knows, and not a piece of a hidden endpoint address, however short.
    shown = lambda value: (isinstance(value, str) and record.word(value) is not None and redactor.text(value) == value
                           and not fetcher.mcp_hides(value))
    paired = None
    if grant is not None:
        whole = shown(grant["name"]) and shown(grant["version"])
        # The digest is over the whole file, a withheld word included: with it, a guess at that word could be tested.
        paired = {"name": grant["name"] if shown(grant["name"]) else "other",
                  "version": grant["version"] if shown(grant["version"]) else "other", "sha256": grant["sha256"] if whole else None}
    results.set_tasks(record.section(
        result, model=model, judge=judge, options=task.options, questions_sha256=hashlib.sha256(data).hexdigest(),
        redactor=redactor, hosted=None if scripted else "provider" if args.base_url is None else "operator",
        local=bool(args.model_local), profile=paired,
        model_limits=model_limits,
        model_id=record.identity(args.provider, args.model, args.base_url, script=script),
        judge_id=None if judge is None else record.identity(args.provider, args.judge_model, args.base_url)))
    if task._client is not None:
        # A server was spoken to, or tried: who it was, and what was written to it, in the words a check uses.
        listed = task.listed
        results.set_mcp(
            endpoint=fetcher.mcp_identity(), command=fetcher.mcp_command_identity(), client=task._client.summary(),
            transport=fetcher.mcp_summary(), teardown=task.teardown, limits=asdict(fetcher.mcp_limits), tasks=True,
            tools={"count": len(listed.tools) if listed is not None else 0, "complete": bool(listed and listed.complete),
                   "reason": (listed.reason or None) if listed is not None else "not-listed", "approx_tokens": None},
            profile=None if paired is None else dict(paired, format=PROFILE_FORMAT, tools=grant["tools"]))
    written = results.write(args.out, trace=trace)["tasks"]
    for condition, state in written["conditions"].items():
        row = written["counts"].get(condition)
        if row is None:
            say(f"{condition}: " + ("not reached" if state["available"] is None else f"unavailable ({state['reason']})"))
            continue
        cut = sum(row["cut"].values())
        say(f"{condition}: {row['correct']} correct of {row['completed']} completed; "
            + (f"{row['ungraded']} not graded, " if row["ungraded"] else "") + f"{cut} cut short, {row['skipped']} skipped"
            + (f"; closed ({state['closed']})" if state["closed"] else ""))
    if written["ended"]:
        say(f"The run ended early: {written['ended']}.")
    if trace is not None and results.trace_note == TRACE_FAILED:
        say("The trace could not be kept: no trace.jsonl was written. The run's other files are not affected.")
    kept = trace is not None and results.trace_note == TRACE_WRITTEN
    say(f"Wrote results.json, requests.jsonl{', trace.jsonl' if kept else ''} and report.md to {args.out}")
    if kept:
        say("trace.jsonl holds portal data and model text, and with them the answers a model got right: "
            "share it as you would the data. A page of it: opendata-agent-check trace " + str(args.out))
    return 0
