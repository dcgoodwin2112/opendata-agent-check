"""Loopback fixture portals: one set of sample datasets served as DKAN and as CKAN.

The response shapes follow the platforms' source (phases/phase-1.md, "Platform
facts"). They are doubles, not the platforms: a field the source does not show
is not invented here.
"""

import copy
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

JSON = "application/json"
CKAN_JSON = "application/json;charset=utf-8"
CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"


def _uuid(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-{n:012x}"


def _table(columns, count):
    return {"fields": list(columns), "rows": [{c: f"{c}-{n}" for c in columns} for n in range(1, count + 1)]}


# kind: "table" (in the datastore), "file" (download only), "empty" (an empty
# datastore), "locked" (the datastore asks for authentication), "offsite" (the
# download is on another origin).
def _resource(n, title, kind="table", columns=("station", "reading", "taken"), rows=7, dictionary=False,
              media="text/csv", fmt="csv", quirk=None, table=None):
    return {"id": _uuid(n), "title": title, "kind": kind, "dictionary": dictionary, "media": media, "format": fmt,
            "quirk": quirk,
            "table": table or (_table(columns, 0 if kind == "empty" else rows) if kind in ("table", "empty", "locked")
                               else None)}


def _quirk(resource, rows, offset, limit):
    """(page, total) as this resource's datastore answers: honestly, unless the resource has a `quirk`."""
    quirk, total = resource.get("quirk"), len(rows)
    if quirk == "ignores-offset":
        offset = 0
    elif quirk == "overlaps":
        offset = max(0, offset - 1)
    elif quirk == "total-drifts":
        total += offset
    elif quirk == "no-total":
        total = None
    elif quirk == "stutter" and 0 < offset < total:
        # Every later page opens with the table's first row again: the counts still add up.
        return [rows[0], *rows[offset + 1:offset + limit]], total
    elif quirk == "cut":
        rows = rows[:max(1, len(rows) // 2)]  # the total still counts them all
    return rows[offset:offset + limit], total


DATASETS = [
    {"id": _uuid(1), "name": "air-quality", "title": "Air quality readings",
     "description": "Hourly air quality readings from the city's monitoring stations.", "licence": CC0,
     "modified": "2026-10-01", "resources": [_resource(101, "Readings 2025", dictionary=True),
                                             _resource(102, "Readings 2026", rows=3)]},
    {"id": _uuid(2), "name": "budget", "title": "Adopted budget",
     "description": "The adopted budget by department and fund.", "licence": CC0, "modified": "2026-07-15",
     "resources": [_resource(201, "Budget lines", columns=("department", "fund", "amount"), dictionary=True),
                   _resource(202, "Budget book", kind="file", media="application/pdf", fmt="pdf")]},
    {"id": _uuid(3), "name": "parks", "title": "Parks",
     "description": "Every park the city maintains.", "licence": CC0, "modified": "2026-03-02",
     "resources": [_resource(301, "Parks list", kind="empty", columns=("park", "acres"))]},
    {"id": _uuid(4), "name": "roads", "title": "Road segments", "description": "", "licence": "",
     "modified": "2025-12-31", "resources": [_resource(401, "Road segments", kind="offsite")]},
    {"id": _uuid(5), "name": "transit", "title": "Transit ridership",
     "description": "Monthly ridership by route.", "licence": CC0, "modified": "2026-11-20",
     "resources": [_resource(500 + n, f"Ridership {2022 + n}", columns=("route", "month", "riders")) for n in range(1, 5)]},
    {"id": _uuid(6), "name": "permits", "title": "Building permits",
     "description": "Permits issued, with the datastore closed to anonymous users.", "licence": CC0,
     "modified": "2026-09-09", "resources": [_resource(601, "Permits", kind="locked", columns=("permit", "issued"))]},
]
# A dataset the catalogue lists but whose metadata call fails.
BROKEN = {"id": _uuid(7), "name": "zoning"}


def send(handler, status, body, content_type=JSON, headers=None):
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def route(fn):
    """A route whose function gets the query as a dict of lists and returns
    (status, body[, content type[, headers]])."""
    def serve(handler):
        send(handler, *fn(parse_qs(urlsplit(handler.path).query, keep_blank_values=True)))
    return serve


def _page(title, body, extra_head=""):
    return (f"<!doctype html><html><head><title>{title}</title>{extra_head}</head>"
            f"<body>{body}</body></html>").encode()


def _local(base, routes, datasets):
    """A private copy of the datasets with this portal's URLs, and its resources by id."""
    datasets = copy.deepcopy(list(datasets))
    _files(base, routes, datasets)
    routes["__datasets__"] = datasets  # not a path: lets a test see what this portal serves
    return datasets, {r["id"]: r for d in datasets for r in d["resources"]}


def _files(base, routes, datasets):
    for dataset in datasets:
        for resource in dataset["resources"]:
            if resource.get("url_override"):
                resource_url = resource["url_override"]
            elif resource["kind"] == "offsite":
                resource_url = f"https://files.test/{resource['id']}.csv"
            else:
                path = f"/files/{resource['id']}.{resource['format']}"
                routes[path] = (200, {"Content-Type": resource["media"]}, b"x" * 4096)
                resource_url = f"{base}{path}"
            resource["url"] = resource_url


# -- DKAN ---------------------------------------------------------------------

DKAN_ROBOTS = b"User-agent: *\nAllow: /\n\nUser-agent: GPTBot\nUser-agent: ClaudeBot\nDisallow: /\n"
DKAN_ROW_LIMIT = 500


def _dkan_error(status, message):
    return status, {"message": message, "status": status, "timestamp": "2026-12-06T00:00:00+00:00"}


def _dkan_dataset(dataset, base, references=True):
    distributions = []
    for resource in dataset["resources"]:
        data = {"@type": "dcat:Distribution", "title": resource["title"], "format": resource["format"],
                "mediaType": resource["media"], "downloadURL": resource["url"]}
        if resource["dictionary"]:
            data["describedBy"] = (resource.get("dictionary_override") or
                                   f"{base}/api/1/metastore/schemas/data-dictionary/items/dict-{resource['id']}")
            data["describedByType"] = "application/vnd.tableschema+json"
        distributions.append({"identifier": resource["id"], "data": data} if references else data)
    document = {"@type": "dcat:Dataset", "identifier": dataset["id"], "title": dataset["title"],
                "description": dataset["description"], "accessLevel": "public", "modified": dataset["modified"],
                "keyword": ["city"] if not references else [{"identifier": _uuid(9000), "data": "city"}],
                "distribution": distributions}
    if dataset["licence"]:
        document["license"] = dataset["licence"]
    return document


def _dkan_query(resource):
    def answer(query):
        if resource["kind"] == "locked":
            return (401, {"message": "No authentication credentials provided."}, JSON,
                    {"WWW-Authenticate": 'Basic realm="Fixture"'})
        if resource["kind"] in ("file", "offsite"):
            return _dkan_error(400, f"No datastore storage found for {resource['id']}:1700000000.")
        if resource["kind"] == "empty":
            return _dkan_error(404, f"The resource {resource['id']} does not contain any data.")
        table = resource["table"]
        asked = [value for name, values in query.items() if name.startswith("properties[") for value in values]
        asked += [value for name, values in query.items() if name.endswith("[property]") for value in values]
        if any(column not in table["fields"] for column in asked):
            return _dkan_error(400, "Column not found.")
        limit = int(query.get("limit", [DKAN_ROW_LIMIT])[0])
        if not 1 <= limit <= DKAN_ROW_LIMIT:
            return _dkan_error(400, "JSON Schema validation failed.")
        offset = int(query.get("offset", [0])[0])
        rows = table["rows"]
        for name, values in query.items():
            if name.endswith("[property]"):
                wanted = query[name.replace("[property]", "[value]")][0]
                rows = [row for row in rows if row[values[0]] == wanted]
        if asked_columns := [v for name, values in query.items() if name.startswith("properties[") for v in values]:
            rows = [{c: row[c] for c in asked_columns} for row in rows]
        shown, total = _quirk(resource, rows, offset, limit)
        return 200, {
            "results": shown, **({} if total is None else {"count": total}),
            "schema": {resource["id"]: {"fields": {c: {"type": "text", "mysql_type": "text"} for c in table["fields"]}}},
            "query": {"limit": limit, "offset": offset, "count": True, "results": True, "schema": True, "keys": True,
                      "resources": [{"id": resource["id"], "alias": "t"}]}}
    return route(answer)


# The whole of validation arm A (phases/phase-4.md): what a model can gain from the file is what it says.
LLMS_TXT = b"""# Fixture portal

> An open data portal. Every dataset and every table can be read through a JSON API, without a key.

## API

- [API description (OpenAPI)](/api/1): every path the API has
- Dataset metadata: `/api/1/metastore/schemas/dataset/items/{dataset identifier}`
- Rows of a table: `/api/1/datastore/query/{distribution identifier}?limit=100&offset=0`; the answer's `count` is the table's number of rows
"""
# The whole of validation arm B: a visible link and RFC 8631's relation, in markup a client reads without JavaScript.
HOME_API_LINK = ('<link rel="service-desc" href="/api/1" type="application/json">',
                 '<p>Developers: the <a rel="service-desc" href="/api/1">API description (OpenAPI)</a> lists every path of the JSON API.</p>')
# Ordinary markup on the home page of every state: links that are not service links and do not lead to the API.
# A check that took any link for the relation would pass on `bare`; a model that follows them learns nothing of the API.
HOME_DECOYS = ('<link rel="stylesheet" href="/site.css"><link rel="alternate" type="application/rss+xml" href="/feed.xml">',
               '<p><a href="/about">About this portal</a> <a rel="help" href="/help">Help</a></p>')
# The `anchor` state, kept as it was served to one real-model run on 9 December 2026 under the name `bare`: an ordinary
# link to the API description, with no service relation. `access.api-link` fails on it, and a model can follow it.
HOME_ANCHOR = ('<link rel="stylesheet" href="/site.css"><link rel="alternate" type="application/json" href="/api/1">',
               '<p><a href="/about">About this portal</a> <a rel="help" href="/api/1">API</a></p>')
# What `home-compact` serves at /api/1 (phases/phase-4.md, stage 8): a description written for this fixture, of
# the paths it serves and nothing else, with what DKAN's own spec files say of each. Every "GET ..." in it can be
# requested as written.
_STATIONS, _AIR = _uuid(101), _uuid(1)
_STRING = {"type": "string"}


def _number(low, high=None, default=None):
    return {"type": "integer", "minimum": low, **({} if high is None else {"maximum": high}),
            **({} if default is None else {"default": default})}


DKAN_API_COMPACT = {
    "openapi": "3.0.2",
    "info": {"title": "API Documentation", "version": "v1",
             "description": "Read access to this portal's datasets and to the rows of their tables. No key is needed. "
                            "Every path below answers GET with JSON."},
    "paths": {
        "/api/1/search": {"get": {
            "summary": "Search the catalogue",
            "description": "One page of the portal's datasets. `total` is the number of datasets found. `results` holds "
                           "the page, one entry for each dataset under the name `dkan_dataset/{identifier}`, with the "
                           "dataset's `identifier` and `title`. Example: GET /api/1/search?page=1&page-size=10",
            "parameters": [{"name": "page", "in": "query", "schema": _number(1, default=1)},
                           {"name": "page-size", "in": "query", "schema": _number(1, 100, 10)}],
            "responses": {"200": {"description": "Ok"}}}},
        "/api/1/metastore/schemas/dataset/items/{identifier}": {"get": {
            "summary": "One dataset's metadata",
            "description": "The dataset as DCAT-US: its title, description, date modified, and `distribution`, one entry "
                           "for each file or table it has. With `show-reference-ids`, each distribution is written as "
                           "`{identifier, data}`: that `identifier` is the `distributionId` the datastore path takes. "
                           f"Example: GET /api/1/metastore/schemas/dataset/items/{_AIR}?show-reference-ids",
            "parameters": [{"name": "identifier", "in": "path", "required": True, "schema": _STRING,
                            "description": "A dataset's identifier, as the search gives it."},
                           {"name": "show-reference-ids", "in": "query", "allowEmptyValue": True, "schema": _STRING,
                            "description": "Present, with no value: show each distribution's identifier."}],
            "responses": {"200": {"description": "Ok"}, "404": {"description": "No such dataset"}}}},
        "/api/1/datastore/query/{distributionId}": {"get": {
            "summary": "Rows of one table",
            "description": "`results` holds the rows asked for, each an object of column name and value. `count` is the "
                           "number of rows that match the conditions, before `limit` and `offset` are applied: with no "
                           "condition, the number of rows in the table. `schema` names the table's columns. A "
                           "distribution that is not a table in the datastore answers 400, 401 or 404. Examples: "
                           f"GET /api/1/datastore/query/{_STATIONS}?limit=2&offset=1 and "
                           f"GET /api/1/datastore/query/{_STATIONS}?conditions[0][property]=station&conditions[0][value]=station-3",
            "parameters": [{"name": "distributionId", "in": "path", "required": True, "schema": _STRING,
                            "description": "A distribution's identifier."},
                           {"name": "limit", "in": "query", "schema": _number(1, DKAN_ROW_LIMIT, DKAN_ROW_LIMIT),
                            "description": "The most rows to return."},
                           {"name": "offset", "in": "query", "schema": _number(0, default=0),
                            "description": "Rows to pass over first."},
                           {"name": "properties", "in": "query", "style": "form", "explode": True,
                            "schema": {"type": "array", "items": _STRING},
                            "description": "Columns to return, written `properties[]=name` once for each. All, if none is named."},
                           {"name": "conditions", "in": "query", "style": "deepObject", "explode": True,
                            "schema": {"type": "array", "items": {"type": "object", "properties": {
                                "property": _STRING, "value": _STRING}}},
                            "description": "Rows in which a column equals a value, written `conditions[0][property]=name` "
                                           "and `conditions[0][value]=value`; a second condition is numbered 1."}],
            "responses": {"200": {"description": "Ok"}, "400": {"description": "Not a table, or a query that is not valid"}}}},
        "/api/1/metastore/schemas/data-dictionary/items/{identifier}": {"get": {
            "summary": "A table's data dictionary",
            "description": "The title and fields (name, title, type) of a table, for a distribution whose metadata names "
                           "one in `describedBy`. That address is this path. "
                           f"Example: GET /api/1/metastore/schemas/data-dictionary/items/dict-{_STATIONS}",
            "parameters": [{"name": "identifier", "in": "path", "required": True, "schema": _STRING}],
            "responses": {"200": {"description": "Ok"}, "404": {"description": "No such dictionary"}}}},
    },
}
DKAN_API_STUB = {
    "openapi": "3.0.2", "info": {"title": "API Documentation", "version": "v1"},
    "paths": {"/api/1/metastore/schemas/dataset/items": {}, "/api/1/metastore/schemas/dataset/items/{identifier}": {},
              "/api/1/datastore/query/{distributionId}": {}, "/api/1/datastore/sql": {}, "/api/1/search": {}}}
# States whose home page names the API description by the relation; they differ in what is served there.
# What `home-dkan` serves at /api/1: a stock DKAN's own description, as that install sent it (tests/data, with a
# notice of where it came from). Served as these bytes, not written out again: DKAN escapes its slashes.
DKAN_API_STOCK = (Path(__file__).parent / "data" / "dkan-api-1.json").read_bytes()
DKAN_LINKED = {"home": DKAN_API_STUB, "home-compact": DKAN_API_COMPACT, "home-dkan": json.loads(DKAN_API_STOCK)}
DKAN_STATES = (None, "bare", "anchor", "llms", "home", "home-compact", "home-dkan")


def dkan_routes(base, datasets=DATASETS, home_markdown=False, state=None):
    """`state` is one of DKAN_STATES: None is the fixture as it has always been (a one-line llms.txt); "bare" has no
    llms.txt; "llms" has LLMS_TXT; "home" has no llms.txt and a home page that names the API description by RFC 8631's
    relation; "anchor" has no llms.txt and an ordinary link to the API description, with no such relation;
    "home-compact" and "home-dkan" are "home" with a fuller body at /api/1 (DKAN_LINKED)."""
    if state not in DKAN_STATES:
        raise ValueError(f"no such fixture state: {state}")
    routes = {
        "/robots.txt": (200, {"Content-Type": "text/plain"}, DKAN_ROBOTS),
        "/llms.txt": (200, {"Content-Type": "text/plain; charset=utf-8"}, b"# Fixture portal\n\n- [API](/api/1)\n"),
        "/api/1/datastore/query/schema": (200, {"Content-Type": JSON}, json.dumps(
            {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": DKAN_ROW_LIMIT}}}).encode()),
    }
    datasets, by_resource = _local(base, routes, datasets)
    listed = datasets + [BROKEN]

    def home(handler):
        if home_markdown and "text/markdown" in handler.headers.get("Accept", ""):
            return send(handler, 200, b"# Fixture portal\n", "text/markdown; charset=utf-8")
        head, body = HOME_API_LINK if state in DKAN_LINKED else ("", "")
        if state is not None:
            more = HOME_ANCHOR if state == "anchor" else HOME_DECOYS
            head, body = head + more[0], body + more[1]
        send(handler, 200, _page("Fixture DKAN portal", f'{body}<div id="root"></div><script src="/app.js"></script>', head),
             "text/html; charset=utf-8", {"X-Generator": "Drupal 10 (https://www.drupal.org)", "X-RateLimit-Limit": "100"})

    routes["/"] = home
    if state == "llms":
        routes["/llms.txt"] = (200, {"Content-Type": "text/plain; charset=utf-8"}, LLMS_TXT)
    elif state is not None:
        routes["/llms.txt"] = (404, {"Content-Type": "text/html; charset=utf-8"}, _page("Not found", "<h1>404</h1>"))
    routes["/api/1"] = (200, {"Content-Type": JSON, "X-Generator": "Drupal 10 (https://www.drupal.org)"},
                        DKAN_API_STOCK if state == "home-dkan" else json.dumps(DKAN_LINKED.get(state, DKAN_API_STUB)).encode())

    def search(query):
        size = min(int(query.get("page-size", [10])[0]), 100)
        page = int(query.get("page", [1])[0])
        chunk = listed[(page - 1) * size:page * size]
        return 200, {"total": str(len(listed)), "facets": [],
                     "results": {f"dkan_dataset/{d['id']}": {"identifier": d["id"], "title": d.get("title", "")} for d in chunk}}

    routes["/api/1/search"] = route(search)
    items = "/api/1/metastore/schemas/dataset/items"
    routes[f"{items}/{BROKEN['id']}"] = route(
        lambda query: _dkan_error(404, f"Error retrieving metadata: dataset {BROKEN['id']} not found."))
    for dataset in datasets:
        routes[f"{items}/{dataset['id']}"] = route(
            lambda query, dataset=dataset: (200, _dkan_dataset(dataset, base, "show-reference-ids" in query)))
        # The decoupled frontend's shell: the same page for every dataset, filled in by JavaScript.
        routes[f"/dataset/{dataset['id']}"] = (200, {"Content-Type": "text/html; charset=utf-8"}, _page(
            "Fixture DKAN portal", '<div id="root"></div><script src="/app.js"></script>'))
        for resource in dataset["resources"]:
            routes[f"/api/1/datastore/query/{resource['id']}"] = _dkan_query(resource)
            if resource["dictionary"]:
                routes[f"/api/1/metastore/schemas/data-dictionary/items/dict-{resource['id']}"] = (
                    200, {"Content-Type": JSON}, json.dumps({"identifier": f"dict-{resource['id']}", "data": {
                        "title": resource["title"],
                        "fields": [{"name": c, "title": c.title(), "type": "string"} for c in resource["table"]["fields"]]}}).encode())

    def sql(query):
        text = query.get("query", [""])[0]
        for resource in by_resource.values():
            if text == f"[SELECT * FROM {resource['id']}][LIMIT 1];" and resource["kind"] == "table":
                return 200, resource["table"]["rows"][:1]
        return _dkan_error(400, "Invalid query string.")

    routes["/api/1/datastore/sql"] = route(sql)
    routes["/data.json"] = route(lambda query: (200, {
        "@context": "https://project-open-data.cio.gov/v1.1/schema/catalog.jsonld", "@id": f"{base}/data.json",
        "@type": "dcat:Catalog", "conformsTo": "https://project-open-data.cio.gov/v1.1/schema",
        "describedBy": "https://project-open-data.cio.gov/v1.1/schema/catalog.json",
        "dataset": [_dkan_dataset(d, base, references=False) for d in datasets]}))
    return routes


# -- a portal under a path ---------------------------------------------------------

ROOT_FILES = ("/robots.txt", "/llms.txt")  # of the host, wherever on it a portal is installed


def under(prefix, build, base, **kwargs):
    """The routes of `build` (dkan_routes or ckan_routes) for a portal installed under `prefix` of its host: every
    route under it, every URL the portal writes under it, and the host's own files where they always are."""
    routes = build(base + prefix, **kwargs)
    return {(name if name in ROOT_FILES or not name.startswith("/") else prefix + name): served for name, served in routes.items()}


# -- CKAN ---------------------------------------------------------------------

CKAN_VERSION = "2.11.3"


def _ckan_ok(result, name="x"):
    return 200, {"help": f"/api/3/action/help_show?name={name}", "success": True, "result": result}, CKAN_JSON


def _ckan_error(status, kind, message, **extra):
    return status, {"help": "/api/3/action/help_show?name=x", "success": False,
                    "error": {"__type": kind, "message": message, **extra}}, CKAN_JSON


def _ckan_package(dataset):
    resources = []
    for position, resource in enumerate(dataset["resources"]):
        resources.append({"id": resource["id"], "package_id": dataset["id"], "name": resource["title"],
                          "url": resource["url"], "format": resource["format"].upper(), "mimetype": resource["media"],
                          "url_type": "upload", "position": position, "state": "active",
                          "datastore_active": resource["kind"] in ("table", "empty", "locked")})
    package = {"id": dataset["id"], "name": dataset["name"], "title": dataset["title"], "notes": dataset["description"],
               "license_id": "cc-zero" if dataset["licence"] else "", "license_title": "CC0 1.0" if dataset["licence"] else "",
               "metadata_modified": dataset["modified"] + "T00:00:00.000000", "private": False, "state": "active",
               "type": "dataset", "num_resources": len(resources), "resources": resources}
    if dataset["licence"]:
        package["license_url"] = dataset["licence"]
    return package


def ckan_routes(base, datasets=DATASETS, sql=False, structured_data=True):
    routes = {
        "/robots.txt": (200, {"Content-Type": "text/plain"}, b"User-agent: *\nDisallow: /dataset/rate/\nAllow: /\n"),
        # No llms.txt: CKAN answers an unknown path with its HTML 404 page; this theme sends it with a 200.
        "/llms.txt": (200, {"Content-Type": "text/html; charset=utf-8"}, _page("Page not found", "<h1>404 Not Found</h1>")),
        "/": (200, {"Content-Type": "text/html; charset=utf-8", "Server": "cloudflare"},
              _page("Fixture CKAN portal", "<h1>Welcome</h1><a href='/dataset/'>Datasets</a>")),
        "/api/1": (404, {"Content-Type": "text/html; charset=utf-8"}, _page("Not found", "<h1>404</h1>")),
    }
    datasets, by_resource = _local(base, routes, datasets)
    listed = sorted([d["name"] for d in datasets] + [BROKEN["name"]])
    by_handle = {**{d["id"]: d for d in datasets}, **{d["name"]: d for d in datasets}}
    action = "/api/3/action"
    routes[f"{action}/status_show"] = route(lambda query: _ckan_ok(
        {"site_title": "Fixture CKAN portal", "site_description": "", "site_url": base, "error_emails_to": None,
         "locale_default": "en", "extensions": ["datastore", "structured_data"], "ckan_version": CKAN_VERSION}))
    routes[f"{action}/package_list"] = route(
        lambda query: _ckan_ok(listed[int(query.get("offset", [0])[0]):][:int(query.get("limit", [10 ** 6])[0])]))

    def package_show(query):
        handle = query.get("id", [""])[0]
        if handle in (BROKEN["id"], BROKEN["name"]):
            # A failed action inside an HTTP 200, as some proxies in front of CKAN produce.
            return 200, {"help": "", "success": False, "error": {"__type": "Internal Server Error",
                                                                 "message": "Internal Server Error"}}, CKAN_JSON
        if handle not in by_handle:
            return _ckan_error(404, "Not Found Error", "Not found")
        return _ckan_ok(_ckan_package(by_handle[handle]))

    routes[f"{action}/package_show"] = route(package_show)

    def datastore_search(query):
        resource = by_resource.get(query.get("resource_id", [""])[0])
        if resource is None or resource["kind"] in ("file", "offsite"):
            return _ckan_error(404, "Not Found Error", 'Not found: Resource "x" was not found.')
        if resource["kind"] == "locked":
            return _ckan_error(403, "Authorization Error", "Access denied: User not authorized to read resource")
        table = resource["table"]
        fields = [f for f in query.get("fields", [""])[0].split(",") if f]
        filters = json.loads(query.get("filters", ["{}"])[0])
        for kind, names in (("fields", fields), ("filters", list(filters))):
            bad = [name for name in names if name not in table["fields"]]
            if bad:
                return 409, {"help": "", "success": False,
                             "error": {kind: [f'invalid value "{bad[0]}"'], "__type": "Validation Error"}}, CKAN_JSON
        limit = min(int(query.get("limit", [100])[0]), 32000)
        offset = int(query.get("offset", [0])[0])
        rows = [dict(row, _id=n) for n, row in enumerate(table["rows"], 1) if all(row[k] == v for k, v in filters.items())]
        if fields:
            rows = [{c: row[c] for c in ["_id", *fields]} for row in rows]
        described = [{"id": "_id", "type": "int"}]
        for column in table["fields"]:
            field = {"id": column, "type": "text"}
            if resource["dictionary"]:
                field["info"] = {"label": column.title(), "notes": f"The {column}."}
            described.append(field)
        shown, total = _quirk(resource, rows, offset, limit)
        return _ckan_ok({"resource_id": resource["id"], "fields": described, "records": shown,
                         "limit": limit, "offset": offset, "include_total": True,
                         **({} if total is None else {"total": total}),
                         "total_was_estimated": resource.get("quirk") == "estimated", "records_format": "objects",
                         "_links": {"start": "/api/3/action/datastore_search", "next": "/api/3/action/datastore_search?offset=5"}})

    routes[f"{action}/datastore_search"] = route(datastore_search)

    def datastore_search_sql(query):
        if not sql:
            return 400, "Bad request - Action name not known: datastore_search_sql", CKAN_JSON
        for resource in by_resource.values():
            if query.get("sql", [""])[0] == f'SELECT * FROM "{resource["id"]}" LIMIT 1' and resource["kind"] == "table":
                return _ckan_ok({"fields": [], "records": resource["table"]["rows"][:1]})
        return _ckan_error(409, "Validation Error", "bad query")

    routes[f"{action}/datastore_search_sql"] = route(datastore_search_sql)
    for dataset in datasets:
        links = "".join(f"<li><a href='{r['url']}'>{r['title']}</a></li>" for r in dataset["resources"])
        head = ""
        if structured_data:
            graph = {"@context": {"schema": "http://schema.org/"}, "@graph": [
                {"@id": f"{base}/dataset/{dataset['id']}", "@type": "schema:Dataset", "schema:name": dataset["title"]}]}
            head = f'<script type="application/ld+json">{json.dumps(graph)}</script>'
        body = _page(f"{dataset['title']} - Fixture CKAN portal",
                     f"<h1>{dataset['title']}</h1><div class='notes'><p>{dataset['description']}</p></div><ul>{links}</ul>",
                     head)
        routes[f"/dataset/{dataset['name']}"] = (200, {"Content-Type": "text/html; charset=utf-8"}, body)
        routes[f"/dataset/{dataset['id']}"] = (302, {"Location": f"/dataset/{dataset['name']}"}, b"")
    return routes
