"""Platform adapters. Each turns a portal's own API into the contract in `model.py`."""

from .ckan import CkanAdapter
from .dkan import DkanAdapter

ADAPTERS = {"dkan": DkanAdapter, "ckan": CkanAdapter}
# Detection order: one request each, stopping at the first that answers as its platform.
DETECT_ORDER = ("dkan", "ckan")
