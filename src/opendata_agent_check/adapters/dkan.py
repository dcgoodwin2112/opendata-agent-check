"""DKAN, through /api/1 (DKAN 2.x and later).

Shapes were read from DKAN's source; see phases/phase-1.md, "Platform facts".
"""

import re
from urllib.parse import unquote
from dataclasses import replace

from .. import jsonio, netpolicy
from ..jsonio import INVALID, as_dict, as_int, as_list, field_names, text, url_text
from ..model import Dataset, DatasetRef, Distribution, Enumeration, Got, ResourceRef, Rows, valid_key
from .base import ENUMERATION_LIMIT, JSON, MAX_DISTRIBUTIONS, Adapter

PAGE_SIZE = 100
_SQL_ID = re.compile(r"[A-Za-z0-9_\-]{1,100}\Z")
_GENERATOR = re.compile(r"Drupal (\d{1,2})\b")
# Messages DKAN gives for a distribution that has no datastore table.
_NO_DATASTORE = ("No datastore storage found", "Could not find identifier and version")
_EMPTY_DATASTORE = "does not contain any data"


_DICTIONARY_ITEM = re.compile(r"/api/1/metastore/schemas/data-dictionary/items/[^/?]+")

class DkanAdapter(Adapter):
    platform = "dkan"
    row_numbers = frozenset({"record_number"})  # in a row only where the portal was set to show it
    marked_routes = re.compile(r"/api/1/(?:metastore/schemas/dataset/items/[^/]+|datastore/query/[^/]+|datastore/sql)\Z")
    api_root = "/api/1"

    def named(self, target) -> tuple:
        path = self.local(target) or ""
        last = unquote(path.rsplit("/", 1)[-1])  # as the portal reads it: "%61bc" is "abc"
        return (last,) if self.marked(target) and path != "/api/1/datastore/sql" and valid_key(last) else ()

    api_guide = (
        "This portal runs DKAN. Its API answers JSON under /api/1.\n"
        "- Search datasets: /api/1/search?fulltext=WORD&page-size=10\n"
        "- One dataset's metadata: /api/1/metastore/schemas/dataset/items/DATASET_ID?show-reference-ids "
        "(each entry of \"distribution\" has an \"identifier\": that is the table's id)\n"
        "- Rows of a table: /api/1/datastore/query/TABLE_ID?limit=100&offset=0 "
        "(the answer has \"results\", the rows; \"count\", the number of rows in the table; and \"schema\")\n"
        "- Chosen columns: add properties[0]=COLUMN&properties[1]=OTHER\n"
        "- Rows where a column equals a value: add conditions[0][property]=COLUMN&conditions[0][value]=VALUE"
        "&conditions[0][operator]=%3D"
    )

    def __init__(self, fetcher, base_path=""):
        super().__init__(fetcher, base_path)
        self._description = None  # the Got from /api/1, once fetched

    def _message(self, document) -> str:
        return self.portal_text(as_dict(document).get("message")) or "the portal gave no message"

    def capabilities(self) -> dict:
        return {"search": True, "datastore": True, "sql": True, "dictionary": True,
                "dcat_us": "expected", "api_description": True}

    # -- detection and description ---------------------------------------

    def _api_root(self) -> Got:
        if self._description is None:
            failure, answer = self.get_json(self.url("/api/1"), purpose="detect-dkan")
            if failure is not None:
                self._description = failure
            else:
                document = as_dict(answer.document)
                paths = as_dict(document.get("paths"))
                if self.here(answer) and answer.status == 200 and isinstance(document.get("openapi"), str) and any(
                        isinstance(path, str) and "/metastore/schemas" in path for path in paths):
                    generator = _GENERATOR.search(answer.response.headers.get("x-generator", ""))
                    self._description = self.got("ok", answer, value={
                        "openapi": text(document["openapi"], 20), "paths": len(paths),
                        "generator": f"Drupal {generator.group(1)}" if generator else None})
                else:
                    self._description = self.got("unsupported", answer, detail=f"/api/1 answered {answer.status} "
                                                 "without a DKAN API description")
        return self._description

    def detect(self) -> Got:
        root = self._api_root()
        if not root.ok:
            return root
        # DKAN exposes no version of its own; the Drupal major version is what the site sends.
        return Got("ok", value={"platform": "dkan", "version": None, "generator": root.value["generator"]},
                   seqs=root.seqs, status=root.status)

    def api_guidance(self, until=None) -> Got:
        result = self.fetcher.fetch(self.url("/api/1"), purpose="api-guidance", accept=JSON, task=True, until=until)
        if result.outcome != "fetched":  # a task request has outcomes of its own, which are not findings
            return Got("not-tested", reason="not-requested", detail="the API description was not read", seqs=tuple(result.seqs))
        response, seqs = result.response, tuple(result.seqs)
        document = jsonio.loads(response.body) if response.status == 200 and not (response.truncated or response.undecoded) else None
        # Shown only when it is what it should be: an OpenAPI document, whole.
        if not (isinstance(document, dict) and isinstance(document.get("openapi"), str) and isinstance(document.get("paths"), dict)):
            return Got("unsupported", detail="/api/1 did not answer with an OpenAPI document", seqs=seqs, status=response.status)
        return Got("ok", value=response.body.decode("utf-8", "replace"), seqs=seqs, status=response.status)

    def api_description(self) -> Got:
        root = self._api_root()
        if not root.ok:
            return root
        return Got("ok", value={"kind": "OpenAPI", "version": root.value["openapi"], "paths": root.value["paths"],
                                "url": self.url("/api/1")}, seqs=root.seqs, status=root.status)

    # -- catalogue --------------------------------------------------------

    def enumerate(self, limit: int = ENUMERATION_LIMIT) -> Got:
        found, skipped, inspected, beyond, total, seqs = set(), 0, 0, False, None, ()
        # Never more pages than the limit needs, whatever the portal answers.
        for page in range(1, -(-limit // PAGE_SIZE) + 1):
            url = self.url("/api/1/search", {"page-size": PAGE_SIZE, "page": page, "sort": "nid",
                                             "sort-order": "asc", "facets": "false"})
            failure, answer = self.get_json(url, purpose="enumerate", extra_safe=("page-size", "sort-order", "facets"))
            if failure is not None:
                return Got(failure.outcome, detail=failure.detail, reason=failure.reason, seqs=seqs + failure.seqs,
                           status=failure.status)
            seqs += answer.seqs
            document = as_dict(answer.document)
            results = document.get("results")
            if answer.status != 200 or not isinstance(results, (dict, list)):
                return Got("error", detail=f"search answered {answer.status}: {self._message(answer.document)}", seqs=seqs,
                           status=answer.status)
            total = as_int(document.get("total"), total)
            entries = results.items() if isinstance(results, dict) else ((None, item) for item in results)
            count = 0
            for name, item in entries:
                count += 1
                if inspected >= limit:
                    beyond = True  # the portal has entries past the window
                    break
                inspected += 1
                identifier = as_dict(item).get("identifier")
                if identifier is None and isinstance(name, str):
                    # Results are keyed "dkan_dataset/{identifier}".
                    identifier = name.partition("/")[2]
                if valid_key(identifier):
                    found.add(identifier)
                else:
                    skipped += 1
            if count < PAGE_SIZE or inspected >= limit:
                break
        truncated = beyond or (total is not None and total > inspected) or (total is None and inspected >= limit)
        return Got("ok", value=Enumeration(tuple(sorted(found)), total, truncated, skipped), seqs=seqs, status=200)

    def dataset_page_url(self, dataset) -> str:
        return self.url(f"/dataset/{self.segment(dataset.ref.key)}")

    def metadata(self, handle: str) -> Got:
        if not valid_key(handle):
            return Got("error", detail="the dataset identifier is not one this tool will request")
        url = self.url(f"/api/1/metastore/schemas/dataset/items/{self.segment(handle)}", {"show-reference-ids": ""})
        failure, answer = self.get_json(url, purpose="metadata", marked=True)
        if failure is not None:
            return failure
        document = answer.document
        if answer.status != 200 or not isinstance(document, dict):
            return self.got("error", answer, detail=f"the dataset answered {answer.status}: {self._message(document)}")
        entries = as_list(document.get("distribution"))
        distributions, unusable, seen = [], 0, set()
        for index, entry in enumerate(entries[:MAX_DISTRIBUTIONS]):
            entry = as_dict(entry)
            # With show-reference-ids each entry is {identifier, data}; without it, the data alone.
            data = as_dict(entry["data"]) if isinstance(entry.get("data"), dict) else entry
            key = entry.get("identifier")
            if key is not None and (not valid_key(key) or key in seen):
                # An identifier this tool will not use, or one already taken by an earlier
                # distribution (the first keeps it): left out, so one key always means one resource.
                unusable += 1
                continue
            seen.add(key)
            dictionary = url_text(data.get("describedBy"))
            distributions.append(Distribution(
                ref=ResourceRef(key, handle, index), title=text(data.get("title")),
                media_type=text(data.get("mediaType"), 100), format=text(data.get("format"), 50),
                download_url=url_text(data.get("downloadURL")), access_url=url_text(data.get("accessURL")),
                dictionary_url=dictionary))
        licence = document.get("license")
        return self.got("ok", answer, value=Dataset(
            ref=DatasetRef(handle, "dkan"), title=text(document.get("title")),
            description=text(document.get("description"), 2000), licence=text(licence, 300),
            modified=text(document.get("modified"), 40), distributions=tuple(distributions),
            skipped_distributions=max(0, len(entries) - MAX_DISTRIBUTIONS) + unusable))

    # -- datastore --------------------------------------------------------

    def query(self, query) -> Got:
        key = query.resource.key
        if not valid_key(key):
            return Got("unsupported", detail="the distribution has no identifier to query by")
        params = [("limit", int(query.limit)), ("offset", int(query.offset)), ("count", "true"), ("results", "true"),
                  ("schema", "true"), ("keys", "true")]
        params += [(f"properties[{n}]", column) for n, column in enumerate(query.columns)]
        for n, (column, value) in enumerate(query.filters):
            params += [(f"conditions[{n}][property]", column), (f"conditions[{n}][value]", value),
                       (f"conditions[{n}][operator]", "=")]
        url = self.url(f"/api/1/datastore/query/{self.segment(key)}", params)
        failure, answer = self.get_json(url, purpose="datastore-query", marked=True, exact=query.exact)
        if failure is not None:
            return failure
        document = answer.document
        if answer.status != 200 or not isinstance(document, dict):
            message = self._message(document)
            if _EMPTY_DATASTORE in message:
                return self.got("ok", answer, value=Rows(total=0))
            if any(marker in message for marker in _NO_DATASTORE):
                return self.got("unsupported", answer, detail=message)
            return replace(self.got("error", answer, detail=f"the query answered {answer.status}: {message}"),
                           raw=text(as_dict(document).get("message"), 4000))  # read by a check, never written
        if not isinstance(document.get("results"), list):
            return self.got("error", answer, detail="the query answered 200 without a list of rows")
        # No more rows are kept than were asked for, whatever the portal sends.
        rows = tuple(row for row in document["results"][:max(0, int(query.limit))] if isinstance(row, dict))
        fields, whole = (), False
        for schema in as_dict(document.get("schema")).values():
            listed = as_dict(schema).get("fields")
            fields = field_names(as_dict(listed))
            whole = isinstance(listed, dict) and len(fields) == len(listed)  # described, and no name dropped
            break
        if not fields and rows:
            fields, whole = field_names(rows[0]), False  # one row's keys are not a schema
        total = as_int(document.get("count"))
        after = query.offset + len(rows)
        return self.got("ok", answer, value=Rows(
            fields=fields, rows=rows, total=total,
            next_offset=after if rows and total is not None and after < total else None,
            limit_applied=as_int(as_dict(document.get("query")).get("limit")), returned=len(document["results"]),
            fields_whole=whole))

    def sql_probe(self, resource) -> Got:
        """One row through the SQL endpoint, by a fixed template."""
        if not (isinstance(resource.key, str) and _SQL_ID.match(resource.key)):
            return Got("not-tested", reason="error", detail="the distribution identifier cannot be put in a query safely")
        url = self.url("/api/1/datastore/sql", {"query": f"[SELECT * FROM {resource.key}][LIMIT 1];"})
        failure, answer = self.get_json(url, purpose="sql", marked=True)
        if failure is not None:
            return failure
        if answer.status == 200 and isinstance(answer.document, list):
            return self.got("ok", answer, value={"rows": len(answer.document)})
        if answer.status == 404:
            return self.got("unsupported", answer, detail="the SQL endpoint is not there")
        return self.got("error", answer, detail=f"the SQL endpoint answered {answer.status}: {self._message(answer.document)}")

    def row_limit(self) -> Got:
        failure, answer = self.get_json(self.url("/api/1/datastore/query/schema"), purpose="row-limit")
        if failure is not None:
            return failure
        limit = as_dict(as_dict(as_dict(answer.document).get("properties")).get("limit"))
        maximum = as_int(limit.get("maximum"))
        if answer.status != 200 or maximum is None:
            return self.got("unsupported", answer, detail="the query schema does not state a row limit")
        return self.got("ok", answer, value=maximum)

    def data_dictionary(self, distribution, rows=None) -> Got:
        if not distribution.dictionary_url:
            return Got("unsupported", detail="the distribution links to no data dictionary")
        # Only the portal's own dictionary endpoint may answer "authentication required"
        # without stopping its origin; any other URL a publisher put there is an ordinary request.
        try:
            origin, target = netpolicy.parse_url(distribution.dictionary_url)
            local = self.local(target) or ""
            own = origin == self.fetcher.origin and local.startswith("/api/1/metastore/schemas/data-dictionary/")
            # The dictionary itself, as the API names one: an identifier and nothing after it. A publisher writes
            # this link, and can write another route under the same prefix (an item's revisions, say).
            item = own and _DICTIONARY_ITEM.fullmatch(local) is not None
        except netpolicy.UrlError:
            own = item = False  # the fetcher will refuse it
        # A link a publisher pointed anywhere else, on this site or another, is not a call to the portal's API.
        purpose = "dictionary" if item else "dictionary-path" if own else "dictionary-link"
        failure, answer = self.get_json(distribution.dictionary_url, purpose=purpose, marked=own)
        if failure is not None:
            return failure
        document = as_dict(answer.document)
        fields = as_list(as_dict(document.get("data")).get("fields")) or as_list(document.get("fields"))
        if answer.status != 200 or answer.document is INVALID:
            return self.got("error", answer, detail=f"the data dictionary answered {answer.status}")
        if not fields:
            return self.got("error", answer, detail="the data dictionary lists no fields")
        return self.got("ok", answer, value={"fields": len(fields)})
