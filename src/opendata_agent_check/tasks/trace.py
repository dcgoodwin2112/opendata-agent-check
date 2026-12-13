"""An opt-in record of what was said in each trial of a task run: written as trace.jsonl.

Everything else a task run writes is counts and fixed words. This holds text: what a model was shown, what it
replied, what its tool calls returned. Every text member is cleaned as a value before it is serialised
(`Redactor.text`, then `Redactor.secrets`), capped, and counted against one byte budget. Never held: an expected
answer or anything made from one (a hand-written question's id is), the name or arguments of a call the client
did not run, a judge's exchange, a key, a header.
"""

import json
import re
import unicodedata

from . import shown

FORMAT = "opendata-agent-check/trace/1"
MAX_BYTES = 16 * 1024 * 1024  # of the whole file, serialised: the reader takes no more
TRIAL_ENTRIES = 60
TEXT, ARGUMENTS, SHORT, NAME = 4000, 1000, 300, 100
CAPS = {"text": TEXT, "arguments": ARGUMENTS, "short": SHORT, "name": NAME}
KINDS = ("asked", "reply", "call", "end", "cut")
STATES = ("ran", "refused", "stopped")
_RESERVED = 1024  # bytes kept back for the header and the entry that says the file was cut
# An address with a query, wherever it stands in a text: read as a URL (as the request log reads one), since as
# free text a quote in a query value ends the value for the redactor and not for a server.
# From a scheme or a leading slash to the next white space: a query's value ends where the address does.
_ADDRESS = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.\-]{1,20}://|(?<![\w/.:])/)[^\s?#]*\?\S*")
_AFTER = ".,;:!?)]}\"'>"  # what ends a sentence, a bracket or a quotation is not part of the address before it


_KEPT = "\n\t"
# Beyond controls (Cc), format characters (Cf) and lone surrogates (Cs): what else takes no room or cannot be told
# from none. Line and paragraph separators, the grapheme joiner, variation selectors, fillers, blank braille, the
# object replacement character, and the vowel and free variation marks that are ignorable by default.
_ALSO_HIDDEN = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u2028\u2029\u2800\u3164\uffa0\ufffc") | {
    chr(code) for code in (*range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0x1D159, 0x1D15A), *range(0xE0100, 0xE01F0))}
_HIDDEN_KINDS = ("Cc", "Cf", "Cs")  # the same in every version of Unicode this tool can run with: no unassigned, no private use


def hidden(character) -> bool:
    return character not in _KEPT and (unicodedata.category(character) in _HIDDEN_KINDS or character in _ALSO_HIDDEN)


def visible(text: str) -> str:
    """A text without what cannot be seen or reorders what can. For the recorder, before anything is cleaned: a
    value split by such a character is then seen whole. Never used after cleaning, where taking a character out
    could put a value back together: the page marks one it finds (`marked`), and takes none out."""
    return "".join(c for c in text if not hidden(c))


def marked(text: str) -> str:
    """As `visible`, with a mark where each such character stood: nothing on either side of it is joined."""
    return "".join("\ufffd" if hidden(c) else c for c in text)


class Trace:
    """The entries of one run, in memory. A method that raises turns the trace off: `failed` is then set, nothing
    more is held, and `dumps` gives None. The run is never the worse for its trace."""

    def __init__(self, redactor, log=None):
        self._redactor, self._log = redactor, log
        self.entries, self.failed, self.full = [], False, False
        self._also = []  # further cleaning only its owner can do: an MCP client's, of the session ids it was given
        self._bytes, self._trial, self._in_trial, self._trial_cut = 0, None, 0, False
        self._dropped = False  # while a value that is not text is cleaned: whether any of it was left out

    def also(self, clean) -> None:
        """Have every text cleaned by one more function, once nothing hidden is left in it and before the run's
        redactor can change any part of what the function looks for, and again after it."""
        self._also.append(clean)

    def _clean(self, value, cap) -> tuple:
        """(text, whether it was cut). Cleaned whole, then cut: a secret is never cut in two and left."""
        if not isinstance(value, str):
            # Cleaned leaf by leaf, then serialised: a secret that holds a quote is not hidden by its own escape.
            # Then once over the whole: a number is no leaf that is cleaned, and a secret can be one.
            self._dropped = False
            text = self._owner(self._redactor.secrets(json.dumps(self._walk(value, cap=cap), ensure_ascii=False, sort_keys=True)))
            return (text[:cap], True) if len(text) > cap or self._dropped else (text, False)
        value = self._owner(visible(value))
        value = _ADDRESS.sub(self._address, value)
        # `data` takes this run's registered secrets, then credential shapes (not what a record labels: this is
        # data); `secrets`, what the fetcher alone can hide (a short piece of an MCP endpoint's address). Then the
        # owners' cleaning again: taking a credential out of the middle of a text can bring two parts of an id together.
        clean = self._owner(self._redactor.secrets(self._redactor.data(value, limit=10 ** 9)))
        return (clean[:cap], True) if len(clean) > cap else (clean, False)

    def _owner(self, text) -> str:
        for clean in self._also:
            text = clean(text)
        return text

    def _address(self, match) -> str:
        """An address in a text, read as a URL. What closes a sentence or a bracket after it is left where it was
        (so `Do you mean /api/1/search?` is read as an address with no query, and comes back as written)."""
        raw = match.group(0)
        address = raw.rstrip(_AFTER)
        return self._redactor.url(address) + raw[len(address):]

    def _member(self, entry, name, value, cap) -> None:
        entry[name], cut = self._clean(value, cap)
        if cut:
            entry.setdefault("cut", []).append(name)  # which member: the page marks that one

    def _walk(self, value, depth=0, cap=ARGUMENTS):
        """A value that is not a string (a call's arguments, a question's list) with every key and every string
        cleaned where it lies, before serialising."""
        if depth > 8:
            self._dropped = True
            return "…"
        if isinstance(value, (dict, list, tuple)) and len(value) > 50:
            self._dropped = True  # what is left out is said, as a cut is
        if isinstance(value, dict):
            return {self._clean(str(key), NAME)[0]: self._walk(item, depth + 1, cap) for key, item in list(value.items())[:50]}
        if isinstance(value, (list, tuple)):
            return [self._walk(item, depth + 1, cap) for item in list(value)[:50]]
        if isinstance(value, str):
            text, cut = self._clean(value, cap)
            self._dropped = self._dropped or cut
            return text
        if value is None or isinstance(value, (bool, int)) or (isinstance(value, float) and value == value and abs(value) != float("inf")):
            return value
        return self._clean(str(value), cap)[0]

    def _add(self, entry, last=False) -> None:
        if self.failed or self.full:
            return
        if not last and (self._trial_cut or self._in_trial >= TRIAL_ENTRIES):
            if not self._trial_cut:
                self._trial_cut = True
                self._add({"kind": "cut", "why": "trial", "trial": self._trial}, last=True)
            return
        size = len(json.dumps(entry, sort_keys=True).encode("utf-8")) + 1
        if self._bytes + size > MAX_BYTES - _RESERVED:
            self.full = True
            self.entries.append({"kind": "cut", "why": "size"})
            return
        self.entries.append(entry)
        self._bytes += size
        self._in_trial += 1

    def _guarded(method):
        def guarded(self, *args, **kwargs):
            if self.failed:
                return None
            try:
                return method(self, *args, **kwargs)
            except Exception:  # whatever went wrong here is the trace's alone
                self.failed, self.entries = True, []
                return None
        return guarded

    @_guarded
    def asked(self, trial, number, condition, attempt, asked, guidance=None) -> None:
        """A trial begins. `number` is the question's place in the question file: never its id."""
        self._trial, self._in_trial, self._trial_cut = trial, 0, False
        entry = {"kind": "asked", "trial": trial, "question": number, "condition": condition, "attempt": attempt, "fields": []}
        self._member(entry, "sentence", asked.sentence, TEXT)
        for name, value in asked.fields:
            part = {}
            self._member(part, "label", name, NAME)
            self._member(part, "value", value, TEXT)
            entry["fields"].append(part)
        if guidance is not None and guidance.text:
            self._member(entry, "guidance", guidance.text, TEXT)
        if guidance is not None and guidance.data is not None:
            self._member(entry, "guidance_data", guidance.data, TEXT)
        self._add(entry)

    @_guarded
    def reply(self, turn, reply) -> None:
        entry = {"kind": "reply", "trial": self._trial, "turn": turn, "stop": reply.stop, "calls": len(reply.calls)}
        self._member(entry, "text", reply.text or "", TEXT)
        self._add(entry)

    @_guarded
    def mark(self) -> int:
        """Where the request log stands: taken before a call is run. None where there is no log, or no trace."""
        return len(self._log.entries) if self._log is not None else None

    def _seqs(self, since) -> list:
        return [entry["seq"] for entry in self._log.entries[since:]][:100] if self._log is not None and since is not None else []

    @_guarded
    def ran(self, turn, number, call, result, since):
        """A call the client ran: its name, arguments and what came back. Returns the entry: `shown` is set on it
        when its result is put in front of the model."""
        entry = {"kind": "call", "trial": self._trial, "turn": turn, "call": number, "state": "ran",
                 "error": bool(result.error), "shown": False, "requests": self._seqs(since)}
        self._member(entry, "name", call.name, NAME)
        self._member(entry, "arguments", call.arguments, ARGUMENTS)
        self._member(entry, "note", result.note or "", SHORT)
        if result.data is not None:
            self._member(entry, "data", result.data, TEXT)
        self._add(entry)
        return entry

    @_guarded
    def not_run(self, turn, number, state, words, since=None) -> None:
        """A call the client refused, or one that ended the trial: the client's own words, and nothing of the
        model's. `words` is fixed text, or the two fixed words of a stop."""
        entry = {"kind": "call", "trial": self._trial, "turn": turn, "call": number, "state": state,
                 "requests": self._seqs(since) if since is not None else []}
        self._member(entry, "note", words if isinstance(words, str) else " ".join(str(word) for word in words), SHORT)
        self._add(entry)

    @_guarded
    def shown(self, entries) -> None:
        for entry in entries:
            if entry is not None:
                entry["shown"] = True

    @_guarded
    def answer(self, text) -> None:
        """The answer as the grader read it, kept for the trial's end."""
        self._answer = self._clean(text, SHORT)

    @_guarded
    def end(self, trial) -> None:
        """Written by the runner, once the trial's outcome and reason are what results.json will say."""
        entry = {"kind": "end", "trial": self._trial, "outcome": trial.outcome, "reason": trial.reason,
                 "declined": bool(trial.declined), "judged": bool(trial.judged)}
        answer = getattr(self, "_answer", None)
        if answer is not None:
            entry["answer"] = answer[0]
            if answer[1]:
                entry["cut"] = ["answer"]
        self._answer = None
        self._add(entry, last=True)

    def dumps(self, header) -> str:
        """The file, or None where the trace failed. `header` is the caller's: versions and the digests of the
        files written beside it."""
        return self._dumps(header)

    @_guarded
    def _dumps(self, header) -> str:
        first = dict(header, kind="header", format=FORMAT, prompt_version=shown.PROMPT_VERSION,
                     caps=dict(CAPS, bytes=MAX_BYTES, trial_entries=TRIAL_ENTRIES))
        text = "".join(json.dumps(entry, sort_keys=True, allow_nan=False) + "\n" for entry in [first, *self.entries])
        if len(text.encode("utf-8")) > MAX_BYTES:
            raise ValueError("a trace larger than its reader takes")  # the header outgrew what is kept back for it
        return text
