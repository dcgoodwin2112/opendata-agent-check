"""Reading an answer out of a model's reply, and scoring it against the established one."""

import re
from decimal import Decimal
from fractions import Fraction

from .questions import MAX_EXPONENT
from .text import normal, unquoted

MAX_ANSWER = 1000
MAX_NUMBER = 120  # characters of a number given as an answer
DECLINE = "NO ANSWER"
TOLERANCE = "0.000001"  # relative, where a question states none
_ANSWER = re.compile(r"ANSWER:[ \t]*(.*)\Z")
_GROUPED = re.compile(r"-?[0-9]{1,3}(,[0-9]{3})+(\.[0-9]+)?\Z")
_INTEGER = re.compile(r"-?[0-9]+\Z")
_DECIMAL = re.compile(r"-?[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]{1,3})?\Z")


def read(text):
    """("answer", text), ("declined", None) or ("none", None): the reply's last line that is not blank
    is the answer line, the decline, or neither."""
    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    if not lines:
        return "none", None
    if lines[-1] == DECLINE:
        return "declined", None
    match = _ANSWER.match(lines[-1])
    answer = match.group(1).strip() if match else ""
    return ("answer", answer) if 0 < len(answer) <= MAX_ANSWER else ("none", None)


def _digits(text) -> str:
    """A number as written, without thousands separators between groups of three."""
    text = unquoted(text)
    return text.replace(",", "") if _GROUPED.match(text) else text


def _exact(text):
    """The number a text writes, exactly, or None: finite and within the bounds an answer may have."""
    if not text.isascii() or len(text) > MAX_NUMBER or not _DECIMAL.match(text):
        return None
    number = Decimal(text)
    # The bounds an established answer has, on the value and not on how it was spelt: 1e40 written out is 41 digits.
    digits = number.as_tuple().digits
    spare = len(digits) - len("".join(map(str, digits)).rstrip("0"))  # zeros that say nothing: 1.0e-40 is 1e-40
    if number and not (-MAX_EXPONENT <= number.adjusted() <= MAX_EXPONENT and number.as_tuple().exponent + spare >= -MAX_EXPONENT):
        return None
    return Fraction(number)


def grade(key, candidate) -> str:
    """"correct", "wrong", or "ungraded" for a kind that needs a judge."""
    if key.kind == "text":
        return "ungraded"
    if key.kind == "integer":
        text = _digits(candidate)
        return "correct" if _INTEGER.match(text) and int(text) == int(key.canonical) else "wrong"
    if key.kind == "number":
        given, wanted = _exact(_digits(candidate)), Fraction(Decimal(key.canonical))
        if given is None:
            return "wrong"
        tolerance = Fraction(Decimal(key.tolerance if key.tolerance is not None else TOLERANCE))
        # In exact rationals: no rounding decides a case at the edge.
        return "correct" if abs(given - wanted) <= tolerance * (abs(wanted) if wanted else 1) else "wrong"
    if key.kind == "key":
        # The identifier exactly; a title as a string is matched.
        titles = {normal(title) for title in key.accept[1:]}
        return "correct" if unquoted(candidate) == key.canonical or normal(candidate) in titles else "wrong"
    return "correct" if normal(candidate) == normal(key.canonical) else "wrong"
