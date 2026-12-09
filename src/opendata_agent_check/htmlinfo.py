"""What a page says to a client that runs no JavaScript."""

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from . import jsonio

_SKIPPED = ("script", "style", "template", "noscript", "svg")
_DATASET_TYPES = ("Dataset", "schema:Dataset", "http://schema.org/Dataset", "https://schema.org/Dataset")
MAX_LINKS = 2000
MAX_BLOCKS = 20
MAX_DEPTH = 6
MAX_NODES = 5000


SERVICE_RELS = ("service-desc", "service-doc")  # RFC 8631: a machine-readable and a human-readable API description
MAX_SERVICE_LINKS = 20
MAX_LINK_HEADER = 16 * 1024  # characters of a Link header that are read
_ASCII_SPACE = re.compile(r"[\t\n\f\r ]+")  # what separates the words of a `rel`, in markup and in a header
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")


_URL_NOISE = re.compile(r"[\t\n\r]")  # removed from anywhere in a URL before it is read (WHATWG URL)
_URL_EDGE = "".join(map(chr, range(0x21)))  # C0 controls and space, stripped from a URL's ends


def _clean(target: str) -> str:
    """A target as a browser reads it: no tab or newline inside it, no control character or space at its ends."""
    return _URL_NOISE.sub("", target).strip(_URL_EDGE)


def _followable(target: str, page: str = "") -> bool:
    """Is this where a client that runs no script can go? A path or an http(s) address: not a script, data or mail
    address, and not the page it is on (a bare fragment, or the page's own address with a fragment: the routes of
    a script that the client does not run)."""
    target = _clean(target)
    if not target or target.startswith("#") or "<" in target or ">" in target or " " in target:
        return False
    scheme = _SCHEME.match(target)
    if scheme is not None and scheme.group(0).lower() not in ("http:", "https:"):
        return False
    if page and "#" in target:
        try:
            return urlsplit(urljoin(page, target))[:4] != urlsplit(page)[:4]  # the same address but for its fragment
        except ValueError:
            return False
    return True


def _rels(value: str) -> list:
    return [rel for rel in _ASCII_SPACE.split(value.lower()) if rel in SERVICE_RELS]


def _split(text: str, separator: str) -> list:
    """The pieces of a header value between separators. A separator inside a quoted string or inside <...> is not
    one. As RFC 8288 reads a value: a quote opens a string only where a parameter's value starts (after `=`), and
    `<` opens a target only where a link-value starts; anywhere else each is an ordinary character, so one
    malformed value does not swallow the next."""
    pieces, piece, quoted, angled, escaped, last, empty = [], [], False, False, False, "", True
    for char in text:
        if escaped:
            escaped = False
        elif quoted:
            quoted, escaped = char != '"', char == "\\"
        elif angled:
            angled = char != ">"
        elif char == '"' and last == "=":
            quoted = True
        elif char == "<" and empty:
            angled = True
        elif char == separator:
            pieces.append("".join(piece))
            piece, last, empty = [], "", True
            continue
        piece.append(char)
        if not char.isspace():
            last, empty = char, False
    return pieces + ["".join(piece)]  # a string or a target left open runs to the end: it is one piece, and names nothing


def header_cut(header) -> bool:
    """Was a Link header longer than is read?"""
    return len(header or "") > MAX_LINK_HEADER


def _header_links(header: str, page: str = "") -> list:
    """(relation, target) for each value of a Link header (RFC 8288) whose first `rel` holds a service relation
    and which is about the page itself (no `anchor`)."""
    found = []
    values = _split((header or "")[:MAX_LINK_HEADER], ",")
    for value in values[:-1] if header_cut(header) else values:  # the value the cut fell in is not read as if whole
        target, *params = _split(value.strip(), ";")
        target = target.strip()
        if not (target.startswith("<") and target.endswith(">")):
            continue
        names = [param.partition("=")[0].strip().lower() for param in params]
        if "anchor" in names:
            continue  # a link from another resource (RFC 8288, 3.2), not from this page
        for param in params:
            name, _, word = param.partition("=")
            if name.strip().lower() == "rel":  # the first one counts; a word inside another parameter's value is not one
                word = word.strip()
                if len(word) > 1 and word[0] == word[-1] == '"':
                    word = re.sub(r"\\(.)", r"\1", word[1:-1])
                rels = _rels(word)
                if rels and _followable(target[1:-1], page):
                    found.append((rels[0], _clean(target[1:-1])))
                break
    return found


class _Links(HTMLParser):
    """`link` and `a` elements whose `rel` holds a service relation, with their targets."""

    def __init__(self, page=""):
        super().__init__(convert_charrefs=True)
        self.found, self._inert, self._page = [], 0, page

    def handle_endtag(self, tag):
        if tag == "template" and self._inert:
            self._inert -= 1

    def handle_starttag(self, tag, attrs):
        if tag == "template":
            self._inert += 1  # what a template holds is no part of the page until a script puts it there
        if tag not in ("link", "a") or self._inert or len(self.found) >= MAX_SERVICE_LINKS:
            return
        attrs = {name: value or "" for name, value in attrs}
        rels = _rels(attrs.get("rel", ""))
        if rels and _followable(attrs.get("href", ""), self._page):
            self.found.append((rels[0], _clean(attrs["href"])))


def service_links(body: bytes, link_header: str = "", page: str = "") -> list:
    """(relation, target, "header" or "html") for each service-desc or service-doc link a page gives a client
    that runs no JavaScript: in its `Link` header, then in its markup. At most MAX_SERVICE_LINKS. A link whose
    target such a client cannot follow (a script address, a fragment of the same page) is not one. `page` is the
    page's own address, where known: a target that is that address with a fragment is the page itself."""
    found = [(rel, target, "header") for rel, target in _header_links(link_header, page)]
    reader = _Links(page)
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
