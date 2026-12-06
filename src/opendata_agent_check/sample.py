"""Which datasets a run looks at: a seeded, repeatable choice."""

import hashlib

DEFAULT_SEED = "opendata-agent-check"
DEFAULT_SIZE = 5
MAX_SAMPLE = 20
MAX_DISTRIBUTIONS = 3  # per sampled dataset


def choose(handles, size: int, seed: str = DEFAULT_SEED) -> tuple:
    """`size` handles in an order fixed by the seed and each handle alone, so a
    dataset keeps its place when others are added or removed."""
    def rank(handle):
        return hashlib.sha256(f"{seed}:{handle}".encode("utf-8")).hexdigest(), handle

    return tuple(sorted(set(handles), key=rank)[:max(0, size)])
