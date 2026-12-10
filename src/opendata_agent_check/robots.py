"""robots.txt parsing and matching per RFC 9309.

Reserved characters: RFC 9309 compares an encoded reserved character as written
("%2F" is not "/"), yet its second encoding example expects a rule holding
"https://" to match a URL holding "https%3A%2F%2F". Both are honoured in the
cautious direction: a disallow rule also matches when the two sides agree once
encoded reserved characters are decoded; an allow rule never does. In that
second comparison a literal "*" or "$" that is not rule syntax is compared in
its encoded form, so "%24" and "$" agree as well.
"""

import re
from dataclasses import dataclass, field

from . import ROBOTS_TOKEN

# RFC 9309 section 2.5: parse at least 500 kibibytes; this parser reads exactly that.
MAX_BYTES = 500 * 1024

_RESERVED = frozenset(":/?#[]@!$&'()*+,;=")
_TOKEN_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_-")
_HEX = frozenset("0123456789abcdefABCDEF")
_BLANK = " \t"
_DELAY = re.compile(r"[0-9]{1,4}(\.[0-9]*)?\Z")


def _loose_path(path: str) -> str:
    return normalise(path, decode_reserved=True).replace("*", "%2A").replace("$", "%24")


def _loose_rule(value: str) -> str:
    rule = normalise(value, decode_reserved=True)
    end = "$" if rule.endswith("$") else ""
    body = rule[: len(rule) - len(end)]
    return body.replace("$", "%24") + end  # "$" is syntax only at the end; "*" always is


def normalise(value: str, decode_reserved: bool = False) -> str:
    """Percent-encoding normal form used on both rule paths and request paths.

    Octets outside ASCII are encoded; an encoded ASCII octet is decoded unless it
    is a reserved character or "%"; remaining triplets get upper-case hex. With
    `decode_reserved`, encoded reserved characters are decoded too, except the
    two that are rule syntax ("*" and "$").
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
            if code < 0x80 and char != "%" and (char not in _RESERVED or (decode_reserved and char not in "*$")):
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

    rules: list = field(default_factory=list)  # (allow, pattern, loose pattern for a disallow or None)
    group: str = "none"  # "specific", "star" or "none"
    agents: frozenset = frozenset()  # every user-agent token the file names
    truncated: bool = False
    crawl_delay: float = None  # seconds the file asks this client to wait between requests (not in RFC 9309)

    def allowed(self, path_and_query: str) -> bool:
        return self.decided(path_and_query)[0]

    def decided(self, path_and_query: str) -> tuple:
        """(allowed, the pattern of the rule that decided it, or None where no rule matched)."""
        path = normalise(path_and_query or "/")
        if path == "/robots.txt":
            return True, None
        loose_path = _loose_path(path_and_query or "/")
        best_length = -1
        best_allow = True
        best_pattern = None
        for allow, pattern, loose in self.rules:
            if not (_matches(pattern, path) or (loose is not None and _matches(loose, loose_path))):
                continue
            length = len(pattern)
            if length > best_length or (length == best_length and allow):
                best_length = length
                best_allow = allow
                best_pattern = pattern
        return best_allow, best_pattern


def parse(body: bytes, *, truncated: bool = False, token: str = ROBOTS_TOKEN) -> Rules:
    """Parse a robots.txt body. `truncated` means the fetcher already cut the body short.

    `token=None` gives the rules for an agent the file does not name (its "*"
    group, if any): no name the file could use stands in for it."""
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

    # Each group's rules are stored once, however many agents share it, so the
    # work stays linear in the size of the file.
    groups: dict = {}  # agent token -> list of groups naming it; a group is [rules, crawl-delay]
    current: list = [[], None]
    current_rules: list = current[0]
    current_agents: set = set()
    in_rules = False
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        # Only space and tab are trimmed: other white space can be part of a path.
        line = raw.split("#", 1)[0].strip(_BLANK)
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip(_BLANK).lower()
        value = value.strip(_BLANK)
        if key == "user-agent":
            if in_rules:
                current = [[], None]
                current_rules = current[0]
                current_agents = set()
                in_rules = False
            agent = _agent_token(value)
            if agent and agent not in current_agents:
                current_agents.add(agent)
                groups.setdefault(agent, []).append(current)
        elif key in ("allow", "disallow"):
            in_rules = True
            if value and current_agents:
                allow = key == "allow"
                loose = None if allow else _loose_rule(value)
                current_rules.append((allow, normalise(value), loose))
        elif key == "crawl-delay":
            # Not in RFC 9309, but widely written. It belongs to the group, and closes nothing.
            # Kept once on the group, not once per agent, so the work stays linear.
            if _DELAY.match(value) and current_agents:
                current[1] = max(current[1] or 0.0, float(value))
        # Any other record (sitemap, unknown) is ignored and closes nothing.

    token = token.lower() if token is not None else None
    if token is not None and token in groups:
        selected, group = groups[token], "specific"
    elif "*" in groups:
        selected, group = groups["*"], "star"
    else:
        selected, group = [], "none"
    chosen = [rule for rules, _ in selected for rule in rules]
    delay = max((asked for _, asked in selected if asked is not None), default=None)
    return Rules(rules=chosen, group=group, agents=frozenset(groups), truncated=truncated, crawl_delay=delay)
