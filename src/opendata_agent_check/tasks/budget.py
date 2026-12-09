"""The run's allowance of model tokens and time, spent by reservation."""

import time


class Budget:
    """`reserve` before a request, then `settle` (it was written) or `release` (it was not).

    The allowance caps what is known when a request is about to be made. An
    estimate is not a bound: a provider can report more than was reserved, the
    report is what is recorded, and the next reservation then fails. So a run can
    pass its allowance by one request's excess and no more.
    """

    def __init__(self, max_tokens, until=None, clock=time.monotonic):
        self.max_tokens, self.until, self._clock = max_tokens, until, clock
        self.used = self.reserved = 0
        self.why = None  # why the last reservation was refused: "tokens" or "time"

    def expired(self) -> bool:
        return self.until is not None and self._clock() >= self.until

    def reserve(self, tokens) -> bool:
        if self.expired():
            self.why = "time"
            return False
        if self.used + self.reserved + tokens > self.max_tokens:
            self.why = "tokens"
            return False
        self.reserved += tokens
        return True

    def settle(self, tokens, usage) -> int:
        """A reservation becomes what the provider reported, or stays as it was. Returns what was recorded."""
        spent = tokens if usage is None else usage[0] + usage[1]
        self.reserved -= tokens
        self.used += spent
        return spent

    def release(self, tokens) -> None:
        self.reserved -= tokens
