"""What a page says to a client that runs no JavaScript."""

import re
from html.parser import HTMLParser

from . import jsonio

_SKIPPED = ("script", "style", "template", "noscript", "svg")
_DATASET_TYPES = ("Dataset", "schema:Dataset", "http://schema.org/Dataset", "https://schema.org/Dataset")
MAX_LINKS = 2000
MAX_BLOCKS = 20
MAX_DEPTH = 6
MAX_NODES = 5000


SERVICE_RELS = ("service-desc", "service-doc")  # RFC 8631: a machine-readable and a human-readable API description
MAX_SERVICE_LINKS = 20
# One parameter of a Link value (RFC 8288): a name, then a token or a quoted string in which a backslash escapes.
_VALUE = r'"(?:[^"\\]|\\.)*"|[^;,"]*'
_LINK_VALUE = re.compile(r'<([^<>]*)>((?:\s*;\s*[^;,="\s]*\s*(?:=\s*(?:' + _VALUE + r'))?)*)')
_PARAMS = re.compile(r';\s*([^;,="\s]*)\s*(?:=\s*(' + _VALUE + r'))?')


class _Links(HTMLParser):
    """`link` and `a` elements whose `rel` holds a service relation, with their targets."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found, self._inert = [], 0

    def handle_endtag(self, tag):
        if tag == "template" and self._inert:
            self._inert -= 1

    def handle_starttag(self, tag, attrs):
        if tag == "template":
            self._inert += 1  # what a template holds is no part of the page until a script puts it there
        if tag not in ("link", "a") or self._inert or len(self.found) >= MAX_SERVICE_LINKS:
            return
        attrs = {name: value or "" for name, value in attrs}
        rels = [rel for rel in attrs.get("rel", "").lower().split() if rel in SERVICE_RELS]
        if rels and attrs.get("href", "").strip():
            self.found.append((rels[0], attrs["href"].strip()))


def service_links(body: bytes, link_header: str = "") -> list:
    """(relation, target, "header" or "html") for each service-desc or service-doc link a page gives a client
    that runs no JavaScript: in its `Link` header, then in its markup. At most MAX_SERVICE_LINKS."""
    found = []
    for target, params in _LINK_VALUE.findall(link_header or ""):
        # The first `rel` parameter is the one that counts (RFC 8288); a word inside another parameter's value is not one.
        named = next((value for name, value in _PARAMS.findall(params) if name.lower() == "rel"), "").strip().strip('"')
        rels = [rel for rel in named.lower().split() if rel in SERVICE_RELS]
        if rels and target.strip():
            found.append((rels[0], target.strip(), "header"))
    reader = _Links()
    try:
        reader.feed(body.decode("utf-8", "replace"))
        reader.close()
    except Exception:  # hostile markup: keep what was read
        pass
    return (found + [(rel, target, "html") for rel, target in reader.found])[:MAX_SERVICE_LINKS]


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.description, self.text, self.links, self.blocks = [], "", [], [], []
        self._skip = []  # open elements whose text is not shown
        self._open = {}  # how many of each are open, so an unmatched end tag costs nothing
        self._in_title = False
        self._block = None

    def handle_starttag(self, tag, attrs):
        attrs = {name: value or "" for name, value in attrs}
        if tag == "script" and attrs.get("type", "").split(";")[0].strip().lower() == "application/ld+json":
            self._block = []
        if tag in _SKIPPED:
            self._skip.append(tag)
            self._open[tag] = self._open.get(tag, 0) + 1
        elif tag == "title" and not self.title and not self._skip:
            self._in_title = True
        elif tag == "meta" and attrs.get("name", "").lower() == "description" and not self.description:
            self.description = attrs.get("content", "")
        elif tag == "a" and attrs.get("href") and len(self.links) < MAX_LINKS and not self._skip:
            self.links.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag == "script" and self._block is not None:
            if len(self.blocks) < MAX_BLOCKS:
                self.blocks.append("".join(self._block))
            self._block = None
        if self._open.get(tag):
            # Close it and anything left open inside it. Each entry is popped once.
            while True:
                closed = self._skip.pop()
                self._open[closed] -= 1
                if closed == tag:
                    break

    def handle_data(self, data):
        if self._block is not None:
            self._block.append(data)
        elif self._in_title:
            self.title.append(data)
        elif not self._skip:
            self.text.append(data)


def _has_dataset(document) -> bool:
    """A schema.org Dataset node anywhere in the document (top level, @graph,
    or nested as another node's property), within a bounded search."""
    pending, seen = [(document, 0)], 0
    while pending and seen < MAX_NODES:
        node, depth = pending.pop()
        seen += 1
        if depth > MAX_DEPTH:
            continue
        if isinstance(node, list):
            pending.extend((item, depth + 1) for item in node[:200])
        elif isinstance(node, dict):
            kinds = node.get("@type")
            kinds = kinds if isinstance(kinds, list) else [kinds]
            if any(kind in _DATASET_TYPES for kind in kinds if isinstance(kind, str)):
                return True
            pending.extend((value, depth + 1) for value in node.values() if isinstance(value, (dict, list)))
    return False


def read(body: bytes) -> dict:
    """title, meta description, visible text, link targets and JSON-LD of an HTML body."""
    reader = _Reader()
    try:
        reader.feed(body.decode("utf-8", "replace"))
        reader.close()
    except Exception:  # hostile markup: keep what was read
        pass
    text = " ".join(" ".join(reader.text).split())
    documents = [jsonio.loads(block.encode("utf-8"), limit=1024 * 1024) for block in reader.blocks]
    return {
        "title": " ".join("".join(reader.title).split()),
        "description": " ".join(reader.description.split()),
        "text": text,
        "links": reader.links,
        "json_ld_blocks": len(documents),
        "json_ld_invalid": sum(1 for document in documents if document is jsonio.INVALID),
        "json_ld_dataset": any(_has_dataset(document) for document in documents if document is not jsonio.INVALID),
    }
