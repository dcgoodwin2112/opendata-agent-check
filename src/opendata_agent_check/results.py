"""The results document, its schema check, and the three output files."""

import json
import os
from datetime import datetime, timezone
from importlib import resources

from . import USER_AGENT, __version__

SCHEMA_VERSION = "0.2"
STATUSES = ("pass", "fail", "refused", "not-applicable", "not-tested")
OUTPUT_FILES = ("results.json", "requests.jsonl", "report.md")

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
    "error": ("not-tested", "error"),
}

_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
    "integer": int, "number": (int, float),
}


SUPPORTED_SCHEMAS = ("0.1", "0.2")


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
    type, enum, required, properties, additionalProperties and items."""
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
            if name in properties:
                errors.extend(validate(value, properties[name], f"{path}.{name}"))
            elif extra is False:
                errors.append(f"{path}: unexpected property")
            elif isinstance(extra, dict):
                errors.extend(validate(value, extra, f"{path}.*"))
    if isinstance(instance, list) and isinstance(schema.get("items"), dict):
        for index, value in enumerate(instance):
            errors.extend(validate(value, schema["items"], f"{path}[{index}]"))
    return errors


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _cell(text) -> str:
    """Untrusted text as a Markdown code span, where nothing renders: no link (not
    even an automatic one for a bare URL), image, emphasis, HTML or table break."""
    text = " ".join(str(text).replace("`", "'").split())
    return "`" + (text.replace("|", "\\|") or " ") + "`"


class Results:
    def __init__(self, fetcher, *, target, vantage="unspecified"):
        self._fetcher = fetcher
        self._redactor = fetcher.redactor
        self._target = self._redactor.url(target)
        self._vantage = self._redactor.text(vantage, limit=80)
        self._started = _now()
        self._findings = []

    def add_finding(self, finding_id, layer, status, summary, *, reason=None, evidence=None, requests=()) -> None:
        if status not in STATUSES:
            raise ValueError("unknown status")
        cleaned = {}
        for name, value in list((evidence or {}).items())[:20]:
            cleaned[str(name)[:40]] = self._redactor.text(value, limit=200) if isinstance(value, str) else value
        self._findings.append(
            {
                "id": finding_id, "layer": layer, "status": status, "reason": reason,
                "summary": self._redactor.text(summary), "evidence": cleaned, "requests": list(requests),
            }
        )

    def add_fetch_failure(self, finding_id, layer, result, what) -> None:
        """Record a finding for a fetch that gave no usable response."""
        status, reason = OUTCOME_TO_FINDING[result.outcome]
        summary = f"{what}: {result.outcome}" + (f" ({result.detail})" if result.detail else "")
        self.add_finding(finding_id, layer, status, summary, reason=reason, requests=result.seqs)

    def document(self) -> dict:
        fetcher = self._fetcher
        origins = fetcher.state_summary()
        limits = fetcher.limits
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
                # Complete means every check ran: no origin stopped, nothing refused or left untested.
                "complete": not any(state["stopped"] for state in origins.values())
                and not any(finding["status"] in ("refused", "not-tested") for finding in self._findings),
                "requests_sent": sum(1 for entry in fetcher.log.entries if entry["sent"]),
                "limits": {
                    "max_requests_per_origin": limits.max_requests,
                    "min_interval_seconds": limits.min_interval,
                    "max_redirects": limits.max_redirects,
                    "max_bytes": limits.max_bytes,
                    "hop_timeout_seconds": limits.hop_timeout,
                    "request_upper_bound": fetcher.upper_bound(),
                },
            },
            "origins": origins,
            "findings": self._findings,
        }

    def report(self, document) -> str:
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
            "- This version runs only the preflight: robots.txt and the page at the target URL.",
            "- Challenge pages are recognised from a short list of vendor signals. One that is not on the list, "
            "or whose only signal is in a body that was not read (a HEAD request, a truncated body), reads as an ordinary response.",
        ]
        if not run["complete"]:
            lines.append("- **The run is incomplete.** A check was refused or not tested, or an origin stopped early; "
                         "see Findings and Origins below.")
        if any(state["stopped"] == "refused-earlier" for state in document["origins"].values()):
            lines.append(
                "- The portal refused this client and no further request was made to it. "
                "To compare, load the same page in your own browser."
            )
        lines += ["", "## Findings", "", "| Check | Status | Summary |", "|---|---|---|"]
        for finding in document["findings"]:
            status = finding["status"] + (f" ({finding['reason']})" if finding["reason"] else "")
            lines.append(f"| {_cell(finding['id'])} | {status} | {_cell(finding['summary'])} |")
        lines += ["", "## Origins", "", "| Origin | Requests | Interval used | robots.txt | Stopped |", "|---|---|---|---|---|"]
        for origin, state in document["origins"].items():
            stopped = f"{state['stopped']}: {state['stop_detail']}" if state["stopped"] else "no"
            used = state["min_interval_seconds"]
            interval = "none sent" if used is None else f"{used:g} s"
            lines.append(f"| {_cell(origin)} | {state['requests']} | {interval} | {_cell(state['robots'])} | {_cell(stopped)} |")
        lines += ["", "Every request, sent or blocked, is in `requests.jsonl`.", ""]
        return "\n".join(lines)

    def write(self, directory) -> dict:
        """Write results.json, requests.jsonl and report.md. Returns the document."""
        document = self.document()
        errors = validate(document, load_schema())
        if errors:
            raise ValueError("results do not match the schema: " + "; ".join(errors[:5]))
        # Compose everything before creating anything, so a failure leaves no partial set.
        contents = {
            "results.json": json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n",
            "requests.jsonl": self._fetcher.log.dumps(),
            "report.md": self.report(document),
        }
        os.makedirs(directory, exist_ok=True)
        existing = [name for name in OUTPUT_FILES if os.path.lexists(os.path.join(directory, name))]
        if existing:
            raise FileExistsError(f"the output directory already holds {existing[0]}")
        # "x" creates each file exclusively and never follows a link someone else left there.
        for name in OUTPUT_FILES:
            with open(os.path.join(directory, name), "x", encoding="utf-8") as handle:
                handle.write(contents[name])
        return document
