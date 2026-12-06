"""Bounded reading of JSON that came from a portal. Nothing in it is trusted."""

import json

INVALID = object()
_CONTROL = {code: " " for code in list(range(0, 32)) + [127]}


def loads(body: bytes, limit: int = 8 * 1024 * 1024):
    """Parse a JSON body, or return INVALID. Never raises on portal content."""
    if not isinstance(body, (bytes, bytearray)) or len(body) > limit:
        return INVALID
    try:
        return json.loads(bytes(body).decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return INVALID


def text(value, bound: int = 200) -> str:
    """A portal string, flattened to one line and cut to a bound. Not a string: empty."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.translate(_CONTROL).split())[:bound]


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
