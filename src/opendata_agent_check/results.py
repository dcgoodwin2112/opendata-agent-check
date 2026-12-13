"""The results document, its schema check, and the three output files."""

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from importlib import resources

from . import USER_AGENT, __version__

SCHEMA_VERSION = "0.5"
STATUSES = ("pass", "fail", "refused", "not-applicable", "not-tested")
OUTPUT_FILES = ("results.json", "requests.jsonl", "report.md")
TRACE_FILE = "trace.jsonl"  # a task run's, where it was asked for (--trace)
TRACE_PAGE = "trace.html"  # the page the trace command makes of it, beside it by default
TRACE_WRITTEN = ("A trace was kept (`trace.jsonl`, asked for with `--trace`): what the model was shown, what it replied and what "
                 "its tool calls returned. It holds portal data and model text, and is as private as they are. An answer "
                 "beside the outcome `correct` is the answer: do not share a trace of questions whose answers must stay private.")
TRACE_FAILED = "A trace was asked for (`--trace`) and could not be kept: no `trace.jsonl` was written. Nothing else is affected."
MAX_ITEMS = 60  # rows kept under one finding
CHECKS_PAGE = "https://github.com/dcgoodwin2112/opendata-agent-check/blob/main/docs/checks.md"
MAX_ERRORS = 50  # schema errors gathered before validation stops looking
LAYERS = {1: "Access", 2: "Catalogue", 3: "Dataset pages", 4: "Data API", 5: "MCP server"}
# Each layer's section of CHECKS_PAGE, by the fragment its heading gets. tests/test_results.py holds these to the page.
WHY = {1: "layer-1-access", 2: "layer-2-catalogue", 3: "layer-3-dataset-pages", 4: "layer-4-data-api", 5: "layer-5-mcp-server"}

# How a fetch outcome that produced no usable response maps to a finding.
OUTCOME_TO_FINDING = {
    "refused": ("refused", None),
    "auth-required": ("refused", "auth-required"),
    "refused-earlier": ("not-tested", "refused-earlier"),
    "robots-disallowed": ("not-tested", "robots-disallowed"),
    "robots-unreachable": ("not-tested", "robots-unreachable"),
    "off-origin": ("not-tested", "off-origin"),
    "budget": ("not-tested", "budget"),
    "blocked-address": ("not-tested", "blocked"),
    "blocked-url": ("not-tested", "blocked"),
    "too-many-redirects": ("not-tested", "error"),
    "deadline": ("not-tested", "error"),  # a task run's time ended while it was still reading the portal
    "error": ("not-tested", "error"),
}

_WORD = re.compile(r"[A-Za-z0-9:._\-]{1,64}\Z")  # a fixed word, a revision date or an address
# Whether files can be named relative to an open directory, here: everywhere this tool is tested but Windows.
_AT = all(call in os.supports_dir_fd for call in (os.open, os.mkdir, os.unlink, os.rmdir, os.stat, os.link))

_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
    "integer": int, "number": (int, float),
}


SUPPORTED_SCHEMAS = ("0.1", "0.2", "0.3", "0.4", "0.5")


def load_schema(version: str = SCHEMA_VERSION) -> dict:
    if version not in SUPPORTED_SCHEMAS:
        raise ValueError("unsupported results schema version")
    text = resources.files("opendata_agent_check").joinpath(f"schema/results-{version}.schema.json").read_text("utf-8")
    return json.loads(text)


def _is_type(value, name: str) -> bool:
    if name in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES[name])


def validate(instance, schema, path="$") -> list:
    """Check an instance against the subset of JSON Schema the results schema uses:
    type, enum, required, properties, additionalProperties, items and maxItems.
    At most MAX_ERRORS or so are kept: a file made to fail everywhere is refused on the first."""
    errors = []
    if "enum" in schema and not any(instance == option and type(instance) is type(option) for option in schema["enum"]):
        errors.append(f"{path}: not one of the allowed values")
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(instance, name) for name in names):
            errors.append(f"{path}: expected {' or '.join(names)}")
            return errors
    if isinstance(instance, dict):
        for name in schema.get("required", []):
            if name not in instance:
                errors.append(f"{path}: missing {name}")
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for name, value in instance.items():
            if len(errors) >= MAX_ERRORS:
                break
            if name in properties:
                errors.extend(validate(value, properties[name], f"{path}.{name}"))
            elif extra is False:
                errors.append(f"{path}: unexpected property")
            elif isinstance(extra, dict):
                errors.extend(validate(value, extra, f"{path}.*"))
    if isinstance(instance, list) and len(instance) > schema.get("maxItems", len(instance)):
        return errors + [f"{path}: too many items"]  # its rows are not looked at
    if isinstance(instance, list) and isinstance(schema.get("items"), dict):
        for index, value in enumerate(instance):
            if len(errors) >= MAX_ERRORS:
                break
            errors.extend(validate(value, schema["items"], f"{path}[{index}]"))
    return errors


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# The checks whose rows are sampled distributions (resources).
OVER_DISTRIBUTIONS = frozenset({
    "api.datastore", "api.pagination", "api.error-names-columns", "api.sql", "api.dictionary", "api.download",
    "mcp.schema", "mcp.rows", "mcp.sample", "mcp.paging", "mcp.error-names-columns",
    "mcp.consistent-total", "mcp.consistent-fields", "mcp.consistent-rows"})


def _cell(text) -> str:
    """Untrusted text as a Markdown code span, where nothing renders: no link (not
    even an automatic one for a bare URL), image, emphasis, HTML or table break."""
    text = " ".join(str(text).replace("`", "'").split())
    return "`" + (text.replace("|", "\\|") or " ") + "`"


def tally(document) -> str:
    """The count of each status and whether every check ran: said of a complete run too."""
    findings = document["findings"]
    counts = ", ".join(f"{count} {status}" for status in STATUSES
                       if (count := sum(1 for finding in findings if finding["status"] == status)))
    whole = ("The run is complete: every check ran, and nothing was refused or left untested. Complete does not mean passing." if document["run"]["complete"]
             else "The run is incomplete: a check, or an item within one, was refused or not tested, or an origin stopped early.")
    return f"{len(findings)} check{'' if len(findings) == 1 else 's'}, by the status of each: {counts}. {whole}"


def publish(directory, contents, private=(), exact=False) -> None:
    """Write files ({name: text}) into a directory: every one or none, and never over or through what is there.
    A name in `private` is made readable by its owner alone, from the moment it is staged. With `exact`, each
    file's bytes are its text's UTF-8 and no line ending is translated: for a set one of which holds digests
    of the others."""
    os.makedirs(directory, exist_ok=True)
    existing = [name for name in contents if os.path.lexists(os.path.join(directory, name))]
    if existing:
        raise FileExistsError(f"the output directory already holds {existing[0]}")
    # All three or none. Each is written whole in a directory of this call's own, then given its real name
    # by a link, which never replaces a file and never follows one someone else left there. The output
    # directory is held open: publishing and taking back are of that directory, whatever its path names later.
    pinned = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)) if _AT else None
    at = {"dir_fd": pinned} if _AT else {}
    inside = (lambda name: name) if _AT else (lambda name: os.path.join(directory, name))
    workspace = ".writing-" + secrets.token_hex(8)
    stage, made, tried = None, False, []
    # The staging directory is held open too, and not through a link: what is written, linked from and
    # removed there is in the directory this call made, whatever its name is made to point at later.
    staged = lambda name: name if _AT else os.path.join(directory, workspace, name)
    try:
        os.mkdir(inside(workspace), 0o700, **at)
        made = True
        if _AT:
            stage = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=pinned)
        within = {"dir_fd": stage} if _AT else {}
        for name in contents:
            handle = os.open(staged(name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if name in private else 0o644, **within)
            with open(handle, "w", encoding="utf-8", newline="" if exact else None) as stream:
                stream.write(contents[name])
        for name in contents:
            tried.append(name)  # before the link: an interrupt after it still finds the file to take back
            os.link(staged(name), inside(name), **({"src_dir_fd": stage, "dst_dir_fd": pinned} if _AT else {}))
    except BaseException:
        for name in tried:
            # Taken back only if it is this call's: the same file as the one staged, not one that was there.
            try:
                if os.path.samestat(os.stat(inside(name), follow_symlinks=False, **at),
                                    os.stat(staged(name), follow_symlinks=False, **within)):
                    os.unlink(inside(name), **at)
            except OSError:
                pass
        raise
    finally:
        if made and (stage is not None or not _AT):  # only what this call made, reached as it was made
            for name in contents:
                try:
                    os.unlink(staged(name), **({"dir_fd": stage} if _AT else {}))
                except OSError:
                    pass
            try:
                os.rmdir(inside(workspace), **at)  # a link put in its place is not a directory, and stays
            except OSError:
                pass
        for descriptor in (stage, pinned):
            if descriptor is not None:
                os.close(descriptor)


class Results:
    def __init__(self, fetcher, *, target, vantage="unspecified"):
        self._fetcher = fetcher
        self._redactor = fetcher.redactor
        self._target = self._redactor.url(target)
        self._vantage = self._redactor.text(vantage, limit=80)
        self._started = _now()
        self._findings = []
        self._platform = None
        self._sample = None
        self._mcp = None
        self._tasks = None
        self.trace_note = None  # one of two fixed sentences, where a task run was asked for a trace
        self._untested = set()  # findings with something refused or not tested, counted before rows are capped
        # For report.md only, as the checks gave them (redaction can make two keys read alike): the rows of the checks
        # made over distributions, and the sampled dataset each distribution is of.
        self._row_keys, self._dataset_of, self._dataset_keys = {}, {}, set()

    def _clean(self, value, limit=200):
        """Everything stored passes through here: text is redacted and bounded,
        other scalars are kept, anything else is dropped."""
        if isinstance(value, str):
            return self._redactor.text(value, limit=limit)
        if value is None or isinstance(value, (bool, int)):
            return value
        if isinstance(value, float):
            return value if value == value and abs(value) != float("inf") else None
        return None

    def add_finding(self, finding_id, layer, status, summary, *, reason=None, evidence=None, requests=(), items=()) -> None:
        if status not in STATUSES:
            raise ValueError("unknown status")
        cleaned = {}
        for name, value in list((evidence or {}).items())[:20]:
            cleaned[str(name)[:40]] = self._clean(value)
        rows, items = [], list(items)
        if status in ("refused", "not-tested") or any(item["status"] in ("refused", "not-tested") for item in items):
            self._untested.add(len(self._findings))
        if len(items) > MAX_ITEMS:
            # What did not pass is kept first: the rows are there to say what to fix.
            items = [item for item in items if item["status"] != "pass"] + [item for item in items if item["status"] == "pass"]
        if finding_id in OVER_DISTRIBUTIONS:
            self._row_keys[len(self._findings)] = [str(item["key"]) for item in items[:MAX_ITEMS]]
        for item in items[:MAX_ITEMS]:
            if item["status"] not in STATUSES:
                raise ValueError("unknown status")
            rows.append({"key": self._clean(str(item["key"]), 140), "status": item["status"],
                         "reason": item.get("reason"), "detail": self._clean(str(item.get("detail") or ""), 240)})
        self._findings.append(
            {
                "id": finding_id, "layer": layer, "status": status, "reason": reason,
                "summary": self._redactor.text(summary, limit=400), "evidence": cleaned, "requests": list(requests),
                "items": rows, "items_omitted": max(0, len(list(items)) - MAX_ITEMS),
            }
        )

    def set_platform(self, name, version, detected_by, base_path="") -> None:
        """`base_path` is the path the platform answered under, "" for the root of the host. It is part of which
        portal this is: masked or cut it could read as another's, so it is kept whole or as the redactor's mark."""
        self._platform = {"name": self._clean(name, 20), "version": self._clean(version, 40),
                          "detected_by": self._clean(detected_by, 80), "base_path": self._redactor.whole(base_path)}

    def set_sample(self, *, seed, reused, enumerated, truncated, datasets) -> None:
        self._dataset_of, self._dataset_keys = {}, {str(d["key"]) for d in datasets}
        for d in datasets:
            for key in d["distributions"]:
                self._dataset_of.setdefault(str(key), str(d["key"]))  # the first sampled dataset that lists it
        self._sample = {
            "seed": self._clean(str(seed), 100), "reused": bool(reused), "enumerated": enumerated, "truncated": truncated,
            "datasets": [{"key": self._clean(str(d["key"]), 140), "found": bool(d["found"]),
                          "distributions": [self._clean(str(key), 140) for key in d["distributions"][:50]],
                          "missing_distributions": [self._clean(str(key), 140) for key in d["missing_distributions"][:50]],
                          "distributions_recorded": bool(d["distributions_recorded"]),
                          "unmatched_distributions": int(d["unmatched_distributions"])} for d in datasets[:50]],
        }

    def set_mcp(self, *, endpoint, client, transport, teardown, tools, limits, profile=None, walk=None, command=None,
                tasks=False) -> None:
        """The MCP section. Every value is a number, a boolean or a fixed word of
        this tool's, but for the endpoint's origin and path, which the operator gave."""
        # Not passed through the redactor: these are this tool's own words and the schema lists them, so a
        # secret that happens to equal one (a path segment "2025-11-25") must not rewrite it. Shapes are checked.
        plain = lambda mapping: {str(name): value if value is None or isinstance(value, (bool, int, float)) or (
            isinstance(value, str) and _WORD.match(value)) else None for name, value in mapping.items()}
        named = None if endpoint is None else dict(endpoint, origin=self._clean(endpoint["origin"], 200),
                                                   path=self._clean(endpoint["path"], 200))
        if command is not None:
            # Its own shapes: a base name that is a plain word or nothing, counts, variable names, an id in hex.
            command = {"name": plain({"name": command["name"]})["name"], "args": int(command["args"]),
                       "passed": int(command["passed"]),
                       "env": [name for name in command["env"] if isinstance(name, str) and _WORD.match(name)],
                       "id": plain({"id": command["id"]})["id"]}
        if profile is not None and profile["sha256"] is None:
            profile = dict(profile, sha256="withheld")  # kept through the word check below, then set to nothing
        self._mcp = {"endpoint": named, "command": command,
                     "mode": "tasks" if tasks else "walk" if walk and walk["calls_sent"] else "list-only", "walk": None if walk is None else plain(walk),
                     "profile": None if profile is None else dict(plain(profile), format=profile["format"]),
                     "client": plain(client), "transport": plain(transport),
                     "teardown": plain({"teardown": teardown})["teardown"], "tools": plain(tools), "limits": plain(limits)}
        if self._mcp["profile"] and self._mcp["profile"]["sha256"] == "withheld":
            self._mcp["profile"]["sha256"] = None
        self._mcp["transport"].pop("endpoint", None)  # the log's label; results name the endpoint above

    def set_tasks(self, section) -> None:
        """A task run's record (`tasks.record.section`). Such a run's file holds no findings and no sample."""
        self._tasks = section

    def add_fetch_failure(self, finding_id, layer, result, what) -> None:
        """Record a finding for a fetch that gave no usable response."""
        status, reason = OUTCOME_TO_FINDING[result.outcome]
        summary = f"{what}: {result.outcome}" + (f" ({result.detail})" if result.detail else "")
        self.add_finding(finding_id, layer, status, summary, reason=reason, requests=result.seqs)

    def document(self) -> dict:
        fetcher = self._fetcher
        origins = fetcher.state_summary()
        limits = fetcher.limits
        tasks = self._tasks
        if tasks is not None:
            from .tasks import record  # here, not at the top: the task package imports this module

            complete = record.complete(tasks, origins)
        else:
            # Complete means every check ran: no origin stopped, nothing refused or left untested.
            complete = not any(state["stopped"] for state in origins.values()) and not self._untested
        return {
            "schema_version": SCHEMA_VERSION,
            "tool": {"name": "opendata-agent-check", "version": __version__},
            "client": {"user_agent": USER_AGENT, "vantage": self._vantage},
            "run": {
                "started": self._started,
                "finished": _now(),
                "target": self._target,
                "origin": str(fetcher.origin),
                "allowed_origins": sorted(str(origin) for origin in fetcher.allowed),
                "allow_private": fetcher.allow_private,
                "complete": complete,
                # Of the portal and an MCP server, as the bound beside it is. A task run's requests to a model
                # are counted in its own record.
                "requests_sent": sum(1 for entry in fetcher.log.entries if entry["sent"] and entry.get("purpose") != "model"),
                "limits": {
                    "max_requests_per_origin": limits.max_requests,
                    "min_interval_seconds": limits.min_interval,
                    "max_redirects": limits.max_redirects,
                    "max_bytes": limits.max_bytes,
                    "hop_timeout_seconds": limits.hop_timeout,
                    "request_upper_bound": fetcher.upper_bound(),
                },
            },
            "platform": self._platform,
            "sample": self._sample if tasks is None else None,
            "mcp": self._mcp,
            "origins": origins,
            "findings": self._findings if tasks is None else [],
            "tasks": tasks,
        }

    def report(self, document) -> str:
        if document["tasks"] is not None:
            from .tasks import record

            lines = record.report(document, _cell)
            if self.trace_note:
                lines = [*lines, "## Trace", "", self.trace_note, ""]
            return "\n".join(lines)
        run = document["run"]
        lines = [
            "# opendata-agent-check report",
            "",
            "## Limits of this run",
            "",
            f"- These results describe one client: `{document['client']['user_agent']}`, "
            f"run from {_cell(document['client']['vantage'])}. They are not a statement about agents in general.",
            f"- Target: {_cell(run['target'])}. Started {run['started']}, finished {run['finished']} (UTC). "
            f"Tool version {document['tool']['version']}.",
            f"- Requests sent: {run['requests_sent']} of at most {run['limits']['request_upper_bound']} "
            f"({run['limits']['max_requests_per_origin']} per origin, one every {run['limits']['min_interval_seconds']:g} s requested; "
            "the interval used is in Origins below).",
            "- The checks cover access, the catalogue, dataset pages and the data API (layers 1 to 4)"
            + (", and what an MCP server lists (layer 5)" if document["mcp"] else "") + ". There is no score.",
        ]
        mcp = document["mcp"]
        if mcp:
            program = mcp.get("command")
            if program:
                where = _cell(program["name"]) if program["name"] else "(name not shown)"
                hidden = f" with {program['args']} argument(s), which are not shown"
                query = (" **It is local code that ran with the operator's permissions**, given these environment variables "
                         f"and no others: {', '.join(program['env']) or 'none'}.")
            else:
                where = _cell(mcp["endpoint"]["origin"] + (mcp["endpoint"]["path"] or ""))
                hidden = " (path not shown, as asked)" if mcp["endpoint"]["path_hidden"] else ""
                query = " A query string was sent with it and is not shown." if mcp["endpoint"]["query"] else ""
            tools = mcp["tools"]
            listed = ("the tool list was not read (see `mcp.connect`)" if tools["reason"] == "not-listed" else
                      f"{tools['count']} tools were listed" + ("" if tools["complete"] else ", not the whole list,"))
            called = ("**no tool was called**" if mcp["mode"] == "list-only" else
                      f"**{mcp['walk']['calls_sent']} tool calls were made**, each one the paired profile permits")
            lines += [
                f"- MCP {'program (stdio)' if program else 'endpoint'}: {where}{hidden}.{query} "
                + (f"Protocol revision {mcp['client']['protocol_version']}"
                   f"{' (no handshake)' if mcp['client'].get('generation') == 'stateless' else ''}. "
                   if mcp["client"].get("protocol_version") else "")
                + f"{'List-only' if mcp['mode'] == 'list-only' else 'Walk'}: {listed} and {called}. "
                f"{mcp['transport']['requests']} MCP {'messages' if program else 'requests'} of at most "
                f"{mcp['limits']['max_requests']}" + ("." if program else "; no `Authorization` header was sent; the endpoint's "
                                                      "own address may grant access."),
                "- **What the MCP server does behind its interface was not observed:** its own requests to the portal, its "
                "caching, and what a tool does when called. Tool descriptions and annotations are the server's claims, "
                "reported as given and trusted for nothing.",
            ]
            if mcp["profile"]:
                lines.append(f"- Profile paired with the endpoint: {_cell(mcp['profile']['name'])}, version "
                             f"{_cell(mcp['profile']['version'])} ({mcp['profile']['tools']} tools). `mcp.profile` says which of "
                             "them the server lists as the profile expects; only those can be called.")
            if mcp["mode"] == "walk":
                lines.append("- The walk's answers are the MCP server's own. The `mcp.consistent-*` findings compare the "
                             "first rows, the total and the field names of each sampled resource with the portal API's, asked "
                             "moments apart in this run, where the profile states the tool's call is comparable with the API's plain query; "
                             "nothing else of an answer is checked. A tool call can change a server; "
                             "that the profile's tools only read is the operator's statement, which this tool cannot verify.")
        platform, sample = document["platform"], document["sample"]
        if platform:
            under = platform.get("base_path")
            lines.append(f"- Platform: {_cell(platform['name'])}, version {_cell(platform['version'] or 'not exposed')} "
                         f"({platform['detected_by']}){f', installed under {_cell(under)}' if under else ''}.")
        if sample:
            listed = "an unknown number of" if sample["enumerated"] is None else sample["enumerated"]
            more = " (the portal has more; only these were listed)" if sample["truncated"] else ""
            how = "reused from an earlier run" if sample["reused"] else f"chosen with seed {_cell(sample['seed'])}"
            lines.append(f"- Sample: {len(sample['datasets'])} of {listed} listed datasets{more}, {how}. "
                         "Results over the sample say nothing certain about the rest of the catalogue.")
        lines += [
            "- Dataset and API shapes follow the platforms' documentation and source. A portal that differs from them "
            "may be reported as failing a check it would pass in practice.",
            "- Challenge pages are recognised from a short list of vendor signals. One that is not on the list, "
            "or whose only signal is in a body that was not read (a HEAD request, a truncated body), reads as an ordinary response.",
        ]
        reasons = {finding["reason"] for finding in document["findings"]} | {
            item["reason"] for finding in document["findings"] for item in finding["items"]}
        if run["requests_sent"] == 0:
            lines.append("- **Nothing was requested.** The findings below say why (a blocked address or scheme, for example); "
                         "none of them describes the portal.")
        if "budget" in reasons:
            lines.append("- **The request budget ran out** (`--max-requests`). Checks marked `budget` were not made; "
                         "that is a limit of this run, not a finding about the portal.")
        made = next((finding["evidence"].get("made_despite_robots") for finding in document["findings"]
                     if finding["id"] == "access.robots-api"), None)
        if isinstance(made, int) and made > 0:
            lines.append(f"- **robots.txt was not followed for {made} API request(s) to the portal**, as asked with "
                         "`--test-disallowed-api`: the operator's word that the API may be tested. The file asks agents not to make "
                         "them; `access.robots-api` says so, and the findings that rest on them describe an API an agent that "
                         "follows robots.txt does not reach. Each is marked in `requests.jsonl`.")
        if not run["complete"]:
            lines.append("- **The run is incomplete.** A check, or an item within one, was refused or not tested, or an origin stopped early; "
                         "see Findings and Origins below.")
        if any(state["stopped"] == "refused-earlier" for state in document["origins"].values()):
            lines.append(
                "- The portal refused this client and no further request was made to it. "
                "To compare, load the same page in your own browser."
            )
        lines += ["", "## Findings", "", tally(document), "",
                  # A bare URL, not a Markdown link: no link is written into a report, so none there can be a portal's.
                  f"Why each check is there, how strong the evidence for it is, and which agents the robots checks name: {CHECKS_PAGE}"]
        details = []

        def of(number, row) -> str:
            """A distribution's row says which sampled dataset it is of: its identifier alone does not lead back to one.
            Only in a check made over distributions, where a key is a distribution's and not a word of this tool's."""
            keys = self._row_keys.get(number, ())
            key = keys[row] if row < len(keys) else None
            if key not in self._dataset_of or key in self._dataset_keys:
                return ""
            return f" of dataset {_cell(self._clean(self._dataset_of[key], 140))}"
        for layer in sorted({finding["layer"] for finding in document["findings"]}):
            lines += ["", f"### {layer}. {LAYERS.get(layer, 'Other')}", ""]
            if layer in WHY and any(finding["layer"] == layer and finding["status"] != "pass" for finding in document["findings"]):
                lines += [f"Why these checks are there: {CHECKS_PAGE}#{WHY[layer]}", ""]  # where one did not pass; a bare URL, as above
            lines += ["| Check | Status | Summary |", "|---|---|---|"]
            for number, finding in enumerate(document["findings"]):
                if finding["layer"] != layer:
                    continue
                status = finding["status"] + (f" ({finding['reason']})" if finding["reason"] else "")
                lines.append(f"| {_cell(finding['id'])} | {status} | {_cell(finding['summary'])} |")
                shown = [(row, item) for row, item in enumerate(finding["items"]) if item["status"] != "pass"]
                if shown:  # a check of one item too: its detail is nowhere else in the report
                    details += ["", f"{_cell(finding['id'])}:", "", "| Item | Status | Detail |", "|---|---|---|"]
                    for row, item in shown:
                        status = item["status"] + (f" ({item['reason']})" if item["reason"] else "")
                        details.append(f"| {_cell(item['key'])}{of(number, row)} | {status} | {_cell(item['detail'])} |")
                    if finding["items_omitted"] and len(shown) == len(finding["items"]):
                        # Rows that did not pass are kept first: where a kept row passed, every row left out passed too.
                        details.append(f"| | | {finding['items_omitted']} more item(s) are not listed; any of them may not have passed |")
        if details:
            lines += ["", "## Items that did not pass", "",
                      "The rows that did not pass, check by check: a sampled dataset or distribution, a tool, or the one "
                      "thing a check looked at, with what was found there."] + details
        lines += ["", "## Origins", "", "| Origin | Requests | Interval used | robots.txt | Stopped |", "|---|---|---|---|---|"]
        for origin, state in document["origins"].items():
            stopped = f"{state['stopped']}: {state['stop_detail']}" if state["stopped"] else "no"
            used = state["min_interval_seconds"]
            interval = "none sent" if used is None else f"{used:g} s"
            lines.append(f"| {_cell(origin)} | {state['requests']} | {interval} | {_cell(state['robots'])} | {_cell(stopped)} |")
        lines += ["", "Every request, sent or blocked, is in `requests.jsonl`.", ""]
        return "\n".join(lines)

    def write(self, directory, trace=None) -> dict:
        """Write results.json, requests.jsonl and report.md. Returns the document. With `trace` (a task run's
        `Trace`), trace.jsonl too, in the same set and readable by its owner alone; where the trace failed, the
        report says so and the other three are written as they would have been."""
        document = self.document()
        errors = validate(document, load_schema())
        if errors:
            raise ValueError("results do not match the schema: " + "; ".join(errors[:5]))
        # Compose everything before creating anything, so a failure leaves no partial set.
        contents = {
            "results.json": json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n",
            "requests.jsonl": self._fetcher.log.dumps(),
        }
        private = ()
        if trace is not None:
            digest = lambda name: hashlib.sha256(contents[name].encode("utf-8")).hexdigest()
            text = trace.dumps({"tool_version": document["tool"]["version"], "results_sha256": digest("results.json"),
                                "requests_sha256": digest("requests.jsonl")})
            if text is None:
                self.trace_note = TRACE_FAILED
            else:
                contents[TRACE_FILE], private, self.trace_note = text, (TRACE_FILE,), TRACE_WRITTEN
        contents["report.md"] = self.report(document)
        publish(directory, contents, private, exact=TRACE_FILE in contents)
        return document
