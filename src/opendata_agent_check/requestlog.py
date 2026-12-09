"""The request log: one entry per hop, sent or blocked. Written as requests.jsonl."""

import json
from datetime import datetime, timezone

from . import USER_AGENT


CONDITIONS = ("alone", "fetch", "fetch-guided", "mcp")  # the task test's; the only words a mark may hold


class RequestLog:
    def __init__(self, redactor):
        self._redactor = redactor
        self.entries: list = []
        self._mark = None

    def mark(self, condition=None, trial=None) -> None:
        """While a trial of the task test runs, every entry says whose it was: its condition (one of four fixed
        words) and the trial's ordinal in the run. Both are this client's; nothing a model or a portal wrote.
        Called with nothing, the mark is taken off."""
        if condition is None:
            self._mark = None
        elif condition not in CONDITIONS or type(trial) is not int or trial < 1:
            raise ValueError("a mark is one of the four conditions and a trial's ordinal")
        else:
            self._mark = (condition, trial)

    def record(self, *, purpose, method, url, origin, sent, outcome, status=None, size=None,
               truncated=False, elapsed_ms=None, address=None, headers=None, detail="", extra_safe=()) -> int:
        """Append an entry and return its sequence number. Everything is redacted here."""
        seq = len(self.entries) + 1
        self.entries.append(
            {
                "seq": seq,
                "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "client": USER_AGENT,
                "purpose": str(purpose)[:60],
                "method": method,
                "url": self._redactor.url(url, extra_safe=extra_safe),
                "origin": str(origin) if origin is not None else None,
                "sent": bool(sent),
                "outcome": outcome,
                "status": status,
                "bytes": size,
                "truncated": bool(truncated),
                "elapsed_ms": elapsed_ms,
                "address": address,
                "headers": self._redactor.headers(headers or {}),
                "detail": self._redactor.text(detail),
            }
        )
        if self._mark is not None:
            self.entries[-1]["condition"], self.entries[-1]["trial"] = self._mark
        return seq

    def dumps(self) -> str:
        return "".join(json.dumps(entry, sort_keys=True) + "\n" for entry in self.entries)

    def write(self, path) -> None:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(self.dumps())
