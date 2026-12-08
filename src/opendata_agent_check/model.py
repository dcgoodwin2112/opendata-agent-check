"""The adapter contract's values. Platform-neutral; nothing here makes a request."""

import re
from dataclasses import dataclass

# An identifier the tool will put in a path, a query or an output file.
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,99}\Z")

OUTCOMES = ("ok", "unsupported", "refused", "not-tested", "error")


def valid_key(value) -> bool:
    return isinstance(value, str) and _KEY.match(value) is not None and ".." not in value


@dataclass(frozen=True)
class DatasetRef:
    key: str  # DKAN: dataset identifier. CKAN: package id.
    platform: str
    name: str = ""  # CKAN: the package name used in page URLs


@dataclass(frozen=True)
class ResourceRef:
    key: str  # DKAN: distribution identifier. CKAN: resource id. None when the portal gave none.
    dataset_key: str
    index: int  # position in this run's metadata; never used across runs

    @property
    def label(self) -> str:
        """What a results row calls this resource."""
        return self.key if self.key else f"{self.dataset_key}#{self.index} (unmatched)"


@dataclass(frozen=True)
class Distribution:
    ref: ResourceRef
    title: str = ""
    media_type: str = ""
    format: str = ""
    download_url: str = ""
    access_url: str = ""
    dictionary_url: str = ""
    datastore_hint: bool = None  # what the portal's metadata says, where it says anything


@dataclass(frozen=True)
class Dataset:
    ref: DatasetRef
    title: str = ""
    description: str = ""
    licence: str = ""
    modified: str = ""
    distributions: tuple = ()
    skipped_distributions: int = 0  # beyond the bound, or with an identifier the tool will not use


@dataclass(frozen=True)
class Enumeration:
    handles: tuple  # what `metadata` accepts, in the adapter's stable order
    total: int = None  # as the portal reports it, where it does
    truncated: bool = False
    skipped: int = 0  # identifiers that failed validation


@dataclass(frozen=True)
class Query:
    resource: ResourceRef
    columns: tuple = ()
    filters: tuple = ()  # (column, value) pairs, equality only
    limit: int = 5
    offset: int = 0
    exact: bool = False  # keep decimals as written, for a comparison; the answer must then be small


@dataclass(frozen=True)
class Rows:
    fields: tuple = ()
    rows: tuple = ()  # held in memory for the run only; never written
    total: int = None
    next_offset: int = None
    limit_applied: int = None
    dictionary_fields: int = None  # fields that carry dictionary information, where the answer shows it
    returned: int = 0  # rows the portal sent, which may be more than were asked for and kept
    total_estimated: bool = False  # the portal says its total is an estimate, not a count
    fields_whole: bool = False  # the answer described its fields and `fields` is all of them (none, for a table with none)


@dataclass(frozen=True)
class Got:
    """What an adapter call produced.

    ok: `value` is set. unsupported: the platform or this portal does not offer
    it. refused: the portal refused (`reason` is "auth-required" for the narrow
    case). not-tested: no usable response (`reason` says why). error: the portal
    answered with an error; `detail` carries its message, unredacted.
    """

    outcome: str
    value: object = None
    detail: str = ""
    reason: str = None
    seqs: tuple = ()
    status: int = None
    raw: str = ""  # an error's full text, for a check to read; never stored

    @property
    def ok(self) -> bool:
        return self.outcome == "ok"
