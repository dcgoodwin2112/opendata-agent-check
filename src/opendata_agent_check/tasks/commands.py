"""The task test's commands. Arguments are checked before anything is requested."""

import math
import os
from datetime import datetime, timezone

from .. import __version__
from ..fetcher import Fetcher, Limits
from ..netpolicy import UrlError
from ..results import Results
from ..run import Options, Run
from ..sample import MAX_SAMPLE
from . import questions as q

QUESTION_FILES = ("questions.json", "requests.jsonl")
QUESTIONS_BUDGET = 120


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
    made, skipped, platform = [], [], None
    if run.adapter is not None:
        platform = run.adapter.platform
        made, skipped = q.generate(q.Source(run.adapter), run.sampled, redactor, seed=args.seed,
                                   per_template=args.per_template)
    contents = {
        "questions.json": q.dump(made, skipped, origin=str(fetcher.origin), platform=platform, seed=args.seed,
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
        f"{sum(1 for question in made if question.template == template)} {template}" for template in q.TEMPLATES) + ".")
    reasons = {}
    for entry in skipped:
        reasons[entry["reason"]] = reasons.get(entry["reason"], 0) + 1
    if reasons:
        say("Not made a question, by reason: " + ", ".join(f"{reason} {count}" for reason, count in sorted(reasons.items())))
    say(f"Wrote questions.json and requests.jsonl to {args.out}")
    return 0 if made else 1
