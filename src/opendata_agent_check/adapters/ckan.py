"""CKAN, through the Action API (CKAN 2.9 and later).

Shapes were read from CKAN's source; see phases/phase-1.md, "Platform facts".
"""

import json
import re
from urllib.parse import parse_qsl
from dataclasses import replace

from ..jsonio import as_dict, as_int, as_list, field_names, text, url_text
from ..model import Dataset, DatasetRef, Distribution, Enumeration, Got, ResourceRef, Rows, valid_key
from .base import ENUMERATION_LIMIT, MAX_DISTRIBUTIONS, Adapter

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_VERSION = re.compile(r"\d{1,2}\.\d{1,3}(\.\d{1,3})?[a-z0-9]{0,8}\Z")


def ckan_denied(status, document) -> bool:
    """CKAN's own "not authorised" answer: 403 with its error envelope."""
    return (status == 403 and document.get("success") is False
            and as_dict(document.get("error")).get("__type") == "Authorization Error")


def _error(document, clean, bound: int = 240) -> str:
    """The portal's error as one line. `clean(text, bound)` redacts and bounds it."""
    if isinstance(document, str):  # an unknown action or a bad request is a bare JSON string
        return clean(document, bound)
    error = as_dict(as_dict(document).get("error"))
    kind = text(error.get("__type"), 60)
    message = clean(error.get("message"), bound)
    if not message:
        # A validation error is {field: [what is wrong with it]}.
        parts = []
        for name, problems in list(error.items())[:20]:
            if name != "__type":
                first = problems[0] if isinstance(problems, list) and problems else problems
                parts.append(f"{text(name, 40)}: {first if isinstance(first, str) else ''}".rstrip(": "))
        message = clean("; ".join(parts), bound)
    return f"{kind}: {message}".strip(": ") or "the portal gave no message"


def _unknown_action(answer) -> bool:
    return answer.status == 400 and isinstance(answer.document, str) and "Action name not known" in answer.document


class CkanAdapter(Adapter):
    internal_columns = frozenset({"_id"})
    row_numbers = internal_columns
    marked_routes = re.compile(r"/api/3/action/(?:package_show|datastore_search|datastore_search_sql)\Z")
    api_root = "/api"

    def named(self, target) -> tuple:
        # By the action asked: a dataset's `id`, a table's `resource_id`. A SQL query names its table inside
        # itself, so a refusal of one is put to no identifier, whatever else the URL carries.
        wanted = {"package_show": "id", "datastore_search": "resource_id"}.get(target.split("?", 1)[0].rsplit("/", 1)[-1])
        values = [value for name, value in parse_qsl(target.partition("?")[2]) if name == wanted]
        return tuple(value for value in values if valid_key(value))

    api_guide = (
        "This portal runs CKAN. Its API answers JSON under /api/3/action; what was asked for is under \"result\".\n"
        "- Search datasets: /api/3/action/package_search?q=WORD&rows=10\n"
        "- One dataset's metadata: /api/3/action/package_show?id=DATASET_ID "
        "(each entry of \"resources\" has an \"id\": that is the table's id)\n"
        "- Rows of a table: /api/3/action/datastore_search?resource_id=TABLE_ID&limit=100&offset=0&include_total=true "
        "(the result has \"records\", the rows; \"total\", the number of rows in the table; and \"fields\")\n"
        "- Chosen columns: add fields=COLUMN,OTHER\n"
        "- Rows where a column equals a value: add filters={\"COLUMN\":\"VALUE\"} (percent-encoded)"
    )
    platform = "ckan"
    auth_answer = staticmethod(ckan_denied)

    def capabilities(self) -> dict:
        return {"search": True, "datastore": "extension", "sql": "extension", "dictionary": "datastore",
                "dcat_us": "extension", "api_description": False}

    def action(self, name: str, params=None, *, purpose, marked=False, extra_safe=(), exact=False):
        """Call an action. Returns (failure, answer, result): `result` is the
        action's result when the call succeeded, otherwise None."""
        failure, answer = self.get_json(self.url(f"/api/3/action/{name}", params), purpose=purpose, marked=marked,
                                        extra_safe=extra_safe, exact=exact)
        if failure is not None:
            return failure, None, None
        document = answer.document
        if answer.status == 200 and isinstance(document, dict) and document.get("success") is True and "result" in document:
            return None, answer, document["result"]
        return None, answer, None

    def _failed(self, answer, what) -> Got:
        # Includes `success: false` inside an HTTP 200.
        got = self.got("error", answer, detail=f"{what} answered {answer.status}: {_error(answer.document, self.portal_text)}")
        return replace(got, raw=_error(answer.document, lambda value, bound: text(value, bound), bound=4000))

    # -- detection and description ---------------------------------------

    def detect(self) -> Got:
        failure, answer, result = self.action("status_show", purpose="detect-ckan")
        if failure is not None:
            return failure
        if not self.here(answer) or not isinstance(result, dict) or not (
                "ckan_version" in result or "site_url" in result or "extensions" in result):
            return self.got("unsupported", answer, detail=f"status_show answered {answer.status} without a CKAN status")
        version = result.get("ckan_version")
        return self.got("ok", answer, value={
            "platform": "ckan", "generator": None,
            "version": version if isinstance(version, str) and _VERSION.match(version) else None})

    def api_description(self) -> Got:
        return Got("unsupported", detail="CKAN publishes no machine-readable description of its API")

    # -- catalogue --------------------------------------------------------

    def enumerate(self, limit: int = ENUMERATION_LIMIT) -> Got:
        # One more than the limit shows whether the portal has more.
        failure, answer, result = self.action("package_list", {"limit": limit + 1}, purpose="enumerate")
        if failure is not None:
            return failure
        if not isinstance(result, list):
            return self._failed(answer, "package_list")
        names = [name for name in result if valid_key(name)]
        skipped = len(result) - len(names)
        truncated = len(result) > limit
        kept = tuple(sorted(set(names[:limit])))
        return self.got("ok", answer, value=Enumeration(kept, None if truncated else len(result), truncated, skipped))

    def dataset_page_url(self, dataset) -> str:
        return self.url(f"/dataset/{self.segment(dataset.ref.name or dataset.ref.key)}")

    def metadata(self, handle: str) -> Got:
        if not valid_key(handle):
            return Got("error", detail="the dataset identifier is not one this tool will request")
        failure, answer, result = self.action("package_show", {"id": handle}, purpose="metadata", marked=True,
                                              extra_safe=("id",))
        if failure is not None:
            return failure
        if not isinstance(result, dict):
            return self._failed(answer, "package_show")
        key = result.get("id")
        if not valid_key(key):
            return self.got("error", answer, detail="the package has no usable id")
        name = result.get("name") if valid_key(result.get("name")) else ""
        entries = as_list(result.get("resources"))
        distributions, unusable, seen = [], 0, set()
        for index, entry in enumerate(entries[:MAX_DISTRIBUTIONS]):
            entry = as_dict(entry)
            active = entry.get("datastore_active")
            if entry.get("id") is not None and (not valid_key(entry.get("id")) or entry["id"] in seen):
                # An identifier this tool will not use, or one already taken by an earlier
                # resource (the first keeps it): left out, so one key always means one resource.
                unusable += 1
                continue
            seen.add(entry.get("id"))
            distributions.append(Distribution(
                ref=ResourceRef(entry.get("id"), key, index),
                title=text(entry.get("name")), media_type=text(entry.get("mimetype"), 100),
                format=text(entry.get("format"), 50), download_url=url_text(entry.get("url")),
                datastore_hint=active if isinstance(active, bool) else None))
        licence = text(result.get("license_id"), 100) or text(result.get("license_title"), 300)
        return self.got("ok", answer, value=Dataset(
            ref=DatasetRef(key, "ckan", name), title=text(result.get("title")),
            description=text(result.get("notes"), 2000), licence=licence,
            modified=text(result.get("metadata_modified"), 40), distributions=tuple(distributions),
            skipped_distributions=max(0, len(entries) - MAX_DISTRIBUTIONS) + unusable))

    # -- datastore --------------------------------------------------------

    def query(self, query) -> Got:
        key = query.resource.key
        if not valid_key(key):
            return Got("unsupported", detail="the resource has no identifier to query by")
        params = {"resource_id": key, "limit": int(query.limit), "offset": int(query.offset), "include_total": "true"}
        if query.columns:
            params["fields"] = ",".join(query.columns)
        if query.filters:
            params["filters"] = json.dumps(dict(query.filters), sort_keys=True)
        failure, answer, result = self.action("datastore_search", params, purpose="datastore-query", marked=True,
                                              extra_safe=("resource_id", "include_total"), exact=query.exact)
        if failure is not None:
            return failure
        if not isinstance(result, dict):
            if _unknown_action(answer):
                return self.got("unsupported", answer, detail="this portal has no datastore API")
            if answer.status == 404:
                return self.got("unsupported", answer, detail="the resource is not in the datastore")
            return self._failed(answer, "datastore_search")
        if not isinstance(result.get("records"), list):
            return self.got("error", answer, detail="datastore_search succeeded without a list of records")
        listed = result.get("fields")
        described = [as_dict(field) for field in as_list(listed)]
        described = [field for field in described if isinstance(field.get("id"), str) and field["id"] != "_id"]
        names = field_names(field["id"] for field in described)
        # Described, and every name but the platform's row number kept.
        whole = isinstance(listed, list) and len(names) == sum(1 for field in listed if as_dict(field).get("id") != "_id")
        # No more rows are kept than were asked for, whatever the portal sends.
        rows = tuple(row for row in result["records"][:max(0, int(query.limit))] if isinstance(row, dict))
        total = as_int(result.get("total"))
        after = query.offset + len(rows)
        return self.got("ok", answer, value=Rows(
            fields=names, rows=rows, total=total, fields_whole=whole,
            total_estimated=result.get("total_was_estimated") is True,
            # `_links.next` is always present, so the total decides whether there is more.
            next_offset=after if rows and total is not None and after < total else None,
            limit_applied=as_int(result.get("limit")),
            dictionary_fields=sum(1 for field in described if as_dict(field.get("info"))), returned=len(result["records"])))

    def sql_probe(self, resource) -> Got:
        """One row through the SQL action, by a fixed template."""
        if not (isinstance(resource.key, str) and _UUID.match(resource.key)):
            return Got("not-tested", reason="error", detail="the resource identifier cannot be put in a query safely")
        failure, answer, result = self.action("datastore_search_sql", {"sql": f'SELECT * FROM "{resource.key}" LIMIT 1'},
                                              purpose="sql", marked=True)
        if failure is not None:
            return failure
        if isinstance(result, dict) and isinstance(result.get("records"), list):
            return self.got("ok", answer, value={"rows": len(result["records"])})
        if _unknown_action(answer):
            return self.got("unsupported", answer, detail="the SQL action is not enabled on this portal")
        return self._failed(answer, "datastore_search_sql")

    def row_limit(self) -> Got:
        return Got("unsupported", detail="CKAN does not publish its row limit")

    def data_dictionary(self, distribution, rows=None) -> Got:
        """CKAN keeps the dictionary in the datastore's field list, so an earlier
        query's answer is where it is read."""
        if rows is None:
            return Got("unsupported", detail="no datastore answer to read a data dictionary from")
        if not rows.dictionary_fields:
            return Got("unsupported", detail="the datastore fields carry no dictionary information")
        return Got("ok", value={"fields": rows.dictionary_fields})
