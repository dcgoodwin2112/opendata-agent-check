"""What a page says to a client that runs no JavaScript."""

from html.parser import HTMLParser

from . import jsonio

_SKIPPED = ("script", "style", "template", "noscript", "svg")
_DATASET_TYPES = ("Dataset", "schema:Dataset", "http://schema.org/Dataset", "https://schema.org/Dataset")
MAX_LINKS = 2000
MAX_BLOCKS = 20
MAX_DEPTH = 6
MAX_NODES = 5000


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
