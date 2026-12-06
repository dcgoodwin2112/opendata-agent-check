"""robots.txt parsing and matching per RFC 9309.

Not implemented: RFC 9309's second encoding example, where reserved characters
inside a rule's query are percent-encoded before comparison. Reserved characters
are compared as written, on both sides (as Google's parser does).
"""

from dataclasses import dataclass, field

from . import ROBOTS_TOKEN

# RFC 9309 section 2.5: parse at least 500 kibibytes; this parser reads exactly that.
MAX_BYTES = 500 * 1024

_RESERVED = frozenset(":/?#[]@!$&'()*+,;=")
_TOKEN_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_-")
_HEX = frozenset("0123456789abcdefABCDEF")


def normalise(value: str) -> str:
    """Percent-encoding normal form used on both rule paths and request paths.

    Octets outside ASCII are encoded; an encoded ASCII octet is decoded unless it
    is a reserved character or "%"; remaining triplets get upper-case hex.
    """
    data = value.encode("utf-8", "surrogateescape")
    out = []
    i = 0
    n = len(data)
    while i < n:
        byte = data[i]
        if byte == 0x25 and i + 2 < n and chr(data[i + 1]) in _HEX and chr(data[i + 2]) in _HEX:
            code = int(data[i + 1 : i + 3].decode("ascii"), 16)
            char = chr(code)
            if code < 0x80 and char not in _RESERVED and char != "%":
                out.append(char)
            else:
                out.append("%%%02X" % code)
            i += 3
        elif byte >= 0x80:
            out.append("%%%02X" % byte)
            i += 1
        else:
            out.append(chr(byte))
            i += 1
    return "".join(out)


def _matches(pattern: str, path: str) -> bool:
    """Match one normalised rule path. "*" is any run of characters; a final "$" anchors the end."""
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    parts = pattern.split("*")
    if len(parts) == 1:
        return path == pattern if anchored else path.startswith(pattern)
    if not path.startswith(parts[0]):
        return False
    pos = len(parts[0])
    for part in parts[1:-1]:
        if not part:
            continue
        found = path.find(part, pos)
        if found < 0:
            return False
        pos = found + len(part)
    last = parts[-1]
    if not last:
        return True
    if anchored:
        return len(path) - len(last) >= pos and path.endswith(last)
    return path.find(last, pos) >= 0


def _agent_token(value: str) -> str:
    if value.startswith("*"):
        return "*"
    end = 0
    while end < len(value) and value[end] in _TOKEN_CHARS:
        end += 1
    return value[:end].lower()


@dataclass
class Rules:
    """The rules that apply to this tool, and what the file named."""

    rules: list = field(default_factory=list)  # (allow: bool, normalised pattern)
    group: str = "none"  # "specific", "star" or "none"
    agents: frozenset = frozenset()  # every user-agent token the file names
    truncated: bool = False

    def allowed(self, path_and_query: str) -> bool:
        path = normalise(path_and_query or "/")
        if path == "/robots.txt":
            return True
        best_length = -1
        best_allow = True
        for allow, pattern in self.rules:
            if not _matches(pattern, path):
                continue
            length = len(pattern)
            if length > best_length or (length == best_length and allow):
                best_length = length
                best_allow = allow
        return best_allow


def parse(body: bytes, *, truncated: bool = False, token: str = ROBOTS_TOKEN) -> Rules:
    """Parse a robots.txt body. `truncated` means the fetcher already cut the body short."""
    if len(body) > MAX_BYTES:
        body = body[:MAX_BYTES]
        truncated = True
    if truncated:
        # A final line cut by a size limit must not become a shorter, broader rule.
        cut = max(body.rfind(b"\n"), body.rfind(b"\r"))
        body = body[: cut + 1] if cut >= 0 else b""
    text = body.decode("utf-8", "surrogateescape")
    if text.startswith("﻿"):
        text = text[1:]

    groups: dict = {}
    current: list = []
    in_rules = False
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            if in_rules:
                current = []
                in_rules = False
            agent = _agent_token(value)
            if agent:
                current.append(agent)
                groups.setdefault(agent, [])
        elif key in ("allow", "disallow"):
            in_rules = True
            if not value:
                continue
            rule = (key == "allow", normalise(value))
            for agent in current:
                groups[agent].append(rule)
        # Any other record (sitemap, crawl-delay, unknown) is ignored and closes nothing.

    token = token.lower()
    if token in groups:
        chosen, group = groups[token], "specific"
    elif "*" in groups:
        chosen, group = groups["*"], "star"
    else:
        chosen, group = [], "none"
    return Rules(rules=list(chosen), group=group, agents=frozenset(groups), truncated=truncated)
