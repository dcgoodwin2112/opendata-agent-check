"""Drafts for a portal's operator, from a finished check run: candidate lines for robots.txt and a skeleton llms.txt.

Nothing is requested. A results file is someone's file: no text of it is copied into a draft. Every character
written is this tool's own, or a value of the run that was parsed here and written anew."""

import re
from datetime import datetime

from . import __version__
from .checks.access import AT_PORTAL
from .compare import CompareError, load
from .netpolicy import UrlError, parse_url
from .results import SCHEMA_VERSION, publish as write  # every file or none, and never over one that is there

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
    if not isinstance(text, str) or not _BASE.match(text) or any(segment in (".", "..") for segment in text.split("/")):
        return None  # a dot segment is a different path to a client that resolves it
    return text


def robots_lines(platform, base) -> list:
    """One route, bounded: the path alone and the path with a query; or the path with an identifier after it. No
    pattern can say "one segment", so the second kind admits what lies beneath an item too (its revisions, say). A
    Disallow that keeps that out is offered as a comment and never as a line: the file may allow those today, and a
    draft closes nothing."""
    lines = []
    for path, takes_identifier, _, _ in ROUTES[platform]:
        lines += ([f"Allow: {base}{path}/", f"# Disallow: {base}{path}/*/"] if takes_identifier else
                  [f"Allow: {base}{path}$", f"Allow: {base}{path}?"])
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
    elif AT_PORTAL not in evidence:
        notes.append(f"No {ROBOTS_DRAFT}: the run does not record whether the portal's own robots.txt was what stopped this tool "
                     "(it was made with an earlier version). Run check again with this version.")
    elif not _count(evidence.get("disallowed_to_this_client")) or not _count(evidence[AT_PORTAL]):
        notes.append(f"No {ROBOTS_DRAFT}: the portal's robots.txt did not stop this tool at the API. It disallowed API requests "
                     "to agents acting for a user, or another host's file stopped this tool there. The run does not record "
                     "which group of a file did, so no line is drafted; see docs/reference.md.")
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
            "# A line that ends in / admits everything beneath an item as well (its revisions, say). The commented",
            "# Disallow under it keeps that out; it also stops a query that holds a /. Remove its # only if the file",
            "# does not allow those today: no line here should close what is open.",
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
        if type(delay) in (int, float) and 0 < delay <= 3600:  # compared as it is: a huge integer is no float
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
