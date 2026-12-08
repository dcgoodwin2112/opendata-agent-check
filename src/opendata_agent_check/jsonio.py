"""Bounded reading of JSON that came from a portal. Nothing in it is trusted."""

import json

from .redact import clip_at_token

INVALID = object()


class Written(float):
    """A decimal that keeps how the portal wrote it: a float alone cannot tell
    0.1 from 0.10000000000000001. It is a float everywhere else. Made only by
    `loads(..., exact=True)`."""

    def __new__(cls, text):
        value = super().__new__(cls, text)
        value.text = text
        return value

# Controls (C0, DEL, C1) become spaces; characters that reorder or hide text are dropped.
_CONTROL = {code: " " for code in list(range(0, 32)) + list(range(127, 160))}
_CONTROL.update({code: None for code in [0x61C, 0xFEFF, *range(0x200B, 0x2010), *range(0x202A, 0x202F), *range(0x2060, 0x206A)]})


def loads(body: bytes, limit: int = 8 * 1024 * 1024, exact: bool = False):
    """Parse a JSON body, or return INVALID. Never raises on portal content.
    `exact` keeps each decimal's text (`Written`), at about four times the memory:
    it is for the one small answer that is compared with another."""
    if not isinstance(body, (bytes, bytearray)) or len(body) > limit:
        return INVALID
    try:
        return json.loads(bytes(body).decode("utf-8-sig"), parse_float=Written if exact else None)
    except (ValueError, RecursionError):
        return INVALID


def text(value, bound: int = 200) -> str:
    """A portal string, flattened to one line and bounded, never cut inside a
    token (see `clip_at_token`). Not a string: empty."""
    if not isinstance(value, str):
        return ""
    return clip_at_token(" ".join(value.translate(_CONTROL).split()), bound)


def url_text(value, bound: int = 8000) -> str:
    """A portal-supplied URL, whole. A URL is never shortened, because a shorter
    one is another address: over the bound, or holding white space, it is dropped."""
    if not isinstance(value, str) or not 0 < len(value) <= bound or any(c <= " " or c == "\x7f" for c in value):
        return ""
    return value


def field_names(names, bound: int = 500) -> tuple:
    """Column names exactly as the portal gave them: they are keys into its rows."""
    return tuple(name for name in names if isinstance(name, str) and name and len(name) <= bound)[:2000]


def as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value) -> list:
    return value if isinstance(value, list) else []


def as_int(value, default=None):
    """An integer, also from the decimal string some portals send; never a boolean."""
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) < 16:
        return int(value)
    return default
