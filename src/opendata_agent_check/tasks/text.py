"""How two spellings of one answer are told to be the same. Shared by admission and grading, so a
question is never admitted as unambiguous under one rule and graded under another."""

import unicodedata

_QUOTES = {'"': '"', "'": "'", "`": "`", "“": "”", "‘": "’"}


def unquoted(text) -> str:
    """Stripped, and without one pair of surrounding quotes."""
    text = text.strip()
    if len(text) >= 2 and _QUOTES.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    return text


def normal(text) -> str:
    """A string as it is compared: composed, unquoted, case folded, runs of white space as one space."""
    return " ".join(unicodedata.normalize("NFC", unquoted(unicodedata.normalize("NFC", text))).casefold().split())
