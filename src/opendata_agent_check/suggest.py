"""Drafts for a portal's operator, from a finished check run: candidate lines for robots.txt and a skeleton llms.txt.

Nothing is requested. A results file is someone's file: no text of it is copied into a draft. Every character
written is this tool's own, or a value of the run that was parsed here and written anew."""

import math
import os
import re
import secrets
from datetime import datetime

from . import __version__
from .compare import CompareError, load
from .netpolicy import UrlError, parse_url
from .results import SCHEMA_VERSION

ROBOTS_DRAFT, LLMS_DRAFT = "robots-draft.txt", "llms-draft.txt"
PLATFORMS = {"ckan": "CKAN", "dkan": "DKAN"}

# The read routes of each platform's API that this tool requests or names to a model: (path under the base, whether
# an identifier follows as a further segment, an example query or segment, what it answers). tests/test_suggest.py
# holds this list to the requests a run makes.
ROUTES = {
    "ckan": (
        ("/api/3/action/status_show", False, "", "what the portal runs"),
        ("/api/3/action/package_list", False, "?limit=100&offset=0", "the identifiers of the datasets"),
        ("/api/3/action/package_search", False, "?q=WORD&rows=10", "search the datasets"),
        ("/api/3/action/package_show", False, "?id=DATASET_ID",
         "one dataset's metadata; each entry of \"resources\" has an \"id\", the table's"),
        ("/api/3/action/datastore_search", False, "?resource_id=TABLE_ID&limit=100&offset=0&include_total=true",
         "rows of a table, with \"fields\" and \"total\""),
        ("/api/3/action/datastore_search_sql", False, "?sql=SELECT", "a SQL query, where the portal has it on"),
    ),
    "dkan": (
        ("/api/1", False, "", "the API's OpenAPI description"),
        ("/api/1/search", False, "?fulltext=WORD&page-size=10", "search the datasets"),
        ("/api/1/metastore/schemas/dataset/items", True, "/DATASET_ID?show-reference-ids",
         "one dataset's metadata; each entry of \"distribution\" has an \"identifier\", the table's"),
        ("/api/1/datastore/query", True, "/TABLE_ID?limit=100&offset=0", "rows of a table, with \"schema\" and \"count\""),
        ("/api/1/datastore/sql", False, "?query=[SELECT * FROM TABLE_ID][LIMIT 10];", "a SQL query"),
        ("/api/1/metastore/schemas/data-dictionary/items", True, "/DICTIONARY_ID", "a data dictionary"),
    ),
}

# Plain segments only: nothing that is syntax in a robots rule ("*", "$"), no escape, no query.
_BASE = re.compile(r"(/[A-Za-z0-9._~-]{1,60}){1,8}\Z")
_PLAIN_PATH = re.compile(r"(/[A-Za-z0-9._~-]{1,80}){1,12}/?\Z")
_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,39}\Z")


class SuggestError(ValueError):
    pass


def _finding(document, finding_id) -> dict:
    return next((finding for finding in document["findings"] if finding["id"] == finding_id), None) or {}


def _count(value) -> int:
    return value if type(value) is int and value > 0 else 0


def base_path(text):
    """A base path as a robots rule can hold it literally: "" for the root, "/segment/..." of plain characters.
    None for anything else."""
    if text in ("", "/"):
        return ""
    return text if isinstance(text, str) and _BASE.match(text) else None


def robots_lines(platform, base) -> list:
    """One route, bounded: the path alone and the path with a query, or the path with an identifier after it."""
    lines = []
    for path, takes_identifier, _, _ in ROUTES[platform]:
        lines += [f"Allow: {base}{path}/"] if takes_identifier else [f"Allow: {base}{path}$", f"Allow: {base}{path}?"]
    return lines


def read(path) -> dict:
    try:
        document = load(path, "the run")
    except CompareError as exc:
        raise SuggestError(str(exc)) from None
    if document["schema_version"] != SCHEMA_VERSION:
        raise SuggestError(f"the run's results are of schema {document['schema_version']}; suggest reads {SCHEMA_VERSION}. "
                           "Run check again with this version")
    if document.get("tasks") is not None:
        raise SuggestError("the run is a task run; suggest reads a check run")
    return document


def drafts(document, platform=None, base=None) -> tuple:
    """({file name: text}, [notes]) for a document that `read` returned. `platform` and `base` are the operator's
    word, taken only where the run recorded none of its own."""
    run = document["run"]
    origin = run.get("origin")
    try:
        if str(parse_url(origin)[0]) != origin:  # an origin as this tool writes one, and nothing after it
            raise UrlError("")
        day = datetime.fromisoformat(run["started"]).date().isoformat()
    except (UrlError, ValueError, TypeError):
        raise SuggestError("the run's origin or date cannot be read") from None

    recorded = document.get("platform") or {}
    told = False
    if recorded.get("name") in ROUTES:
        if platform is not None or base is not None:
            raise SuggestError("the run recorded the portal's platform and path; --platform and --base-path are for a run that did not")
        platform, base = recorded["name"], base_path(recorded.get("base_path"))
        version = recorded.get("version")
        version = version if isinstance(version, str) and _VERSION.match(version) else None
    else:
        if (platform is None) != (base is None):
            raise SuggestError("give --platform and --base-path together (--base-path / for an installation at the root of the host)")
        if platform is not None:
            if platform not in ROUTES or base_path(base) is None:
                raise SuggestError("--base-path is / or plain segments such as /data: letters, digits, '.', '_', '~' and '-'")
            base, told = base_path(base), True
        version = None
    routes = platform is not None and base is not None

    notes, files = [], {}
    state = (document.get("origins") or {}).get(origin) or {}
    made = f"written by opendata-agent-check {__version__} from a run of {origin} on {day}"
    by = (f"{PLATFORMS[platform]}, installed at {base or '/'}: the operator's word (--platform, --base-path), not detected by the run"
          if told else f"{PLATFORMS[platform]}, installed at {base or '/'}, as the run detected") if routes else ""

    api = _finding(document, "access.robots-api")
    evidence = api.get("evidence") or {}
    if api.get("status") != "fail":
        notes.append(f"No {ROBOTS_DRAFT}: the run did not find robots.txt disallowing an API request.")
    elif not _count(evidence.get("disallowed_to_this_client")):
        notes.append(f"No {ROBOTS_DRAFT}: robots.txt disallowed API requests to agents acting for a user, not to this tool. "
                     "The run does not record which group of the file stopped them, so no line is drafted; see docs/reference.md.")
    elif state.get("robots_group") != "star":
        notes.append(f"No {ROBOTS_DRAFT}: the rules that stopped this tool are not those of the group for agents the file "
                     "does not name (User-agent: *), so lines for that group would not be the fix.")
    elif not routes:
        notes.append(f"No {ROBOTS_DRAFT}: " + (
            "the run did not detect the platform. Give --platform and --base-path." if platform is None else
            "the path the portal is installed under cannot be written into a robots.txt rule as it stands."))
    else:
        files[ROBOTS_DRAFT] = "\n".join([
            f"# DRAFT lines for robots.txt, {made}.",
            "# Not a recommendation of whom to admit: that is the operator's to decide.",
            "#",
            "# The run found that robots.txt disallows this tool's requests to the portal's API, under the group",
            "# for agents the file does not name (User-agent: *). An agent that follows the file cannot use the API.",
            "# The lines below are candidates. Put them inside that group, then check them against the whole file:",
            "# - a longer Disallow in the file still wins over them;",
            "# - a group that names an agent replaces the * group for that agent, and these lines do not reach it.",
            "# Run the check again afterwards to see what an agent now finds.",
            "#",
            f"# They cover the read routes of the API this tool uses ({by}).",
            "# Not covered: where a redirect leads, another host, a data dictionary a publisher linked at some other",
            "# route, downloads and dataset pages. robots.txt is a request to automated clients, not access control.",
            "",
            *robots_lines(platform, base),
            "",
        ])

    llms = _finding(document, "access.llms-txt")
    if llms.get("status") == "pass":
        notes.append(f"No {LLMS_DRAFT}: the portal has an llms.txt.")
    else:
        lines = [
            f"<!-- DRAFT of an llms.txt, {made}. -->",
            f"<!-- Fill in every TODO, delete these comments, and serve the file at {origin}/llms.txt -->",
            "",
            "# TODO: the portal's name",
            "",
            "> TODO: one or two sentences on what data this portal holds, who publishes it and how current it is.",
            "",
            "## API",
            "",
        ]
        if routes:
            lines.append(f"This portal runs {PLATFORMS[platform]}{f' {version}' if version else ''}. Its API answers JSON; "
                         "public data needs no key." + (" (TODO: confirm; the platform was not detected by the run.)" if told else ""))
            lines.append("")
            lines += [f"- `{origin}{base}{path}{example}`: {what}" for path, _, example, what in ROUTES[platform]]
        else:
            lines.append("TODO: where the API is and the requests an agent should make (the run did not detect the platform, "
                         "or the path it is installed under could not be written here).")
        described = (_finding(document, "api.description").get("evidence") or {})
        link = described.get("url")
        try:
            ours = (described.get("description") == "advertised" and isinstance(link, str)
                    and str((parsed := parse_url(link))[0]) == origin and _PLAIN_PATH.match(parsed[1]) is not None)
        except UrlError:
            ours = False
        if ours:
            lines.append(f"- [API description]({origin}{parse_url(link)[1]}): machine-readable, published by the portal")
        delay = state.get("crawl_delay_seconds")
        if type(delay) in (int, float) and math.isfinite(delay) and 0 < delay <= 3600:
            lines += ["", f"Please wait {delay:g} seconds between requests, as robots.txt asks."]
        lines += ["", "## Catalogue", ""]
        lines.append("- TODO: the address of the DCAT-US catalogue (the run read one; it does not record where it was found)"
                     if _finding(document, "catalogue.dcat-us").get("status") == "pass" else
                     "- TODO: the address of a machine-readable catalogue of every dataset, if the portal publishes one")
        if document.get("mcp"):
            lines += ["", "## MCP server", "", "- TODO: the server's public endpoint, if agents may use it"]
        lines += ["", "## Terms", "", "- TODO: the licence the data is under, or where each dataset states its own",
                  "- TODO: whom to contact about the data or the API", ""]
        files[LLMS_DRAFT] = "\n".join(lines)
    return files, notes


def write(directory, files) -> None:
    """Every file or none, and never over one that is there."""
    os.makedirs(directory, exist_ok=True)
    existing = [name for name in files if os.path.lexists(os.path.join(directory, name))]
    if existing:
        raise FileExistsError(f"the output directory already holds {existing[0]}")
    staged, linked = [], []
    try:
        for name, text in files.items():
            temporary = os.path.join(directory, f".writing-{secrets.token_hex(8)}")
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
            staged.append(temporary)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(text)
        for temporary, name in zip(staged, files):
            os.link(temporary, os.path.join(directory, name))  # a link never replaces a file put there meanwhile
            linked.append(name)
    except OSError:
        for name in linked:
            os.unlink(os.path.join(directory, name))
        raise
    finally:
        for temporary in staged:
            try:
                os.unlink(temporary)
            except OSError:
                pass
