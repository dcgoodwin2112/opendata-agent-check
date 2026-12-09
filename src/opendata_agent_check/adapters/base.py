"""What every adapter shares: how a request is made and how its answer is read."""

from dataclasses import dataclass
from urllib.parse import quote, unquote, urlencode

from .. import jsonio
from ..fetcher import www_authenticate_only
from ..model import Got
from ..results import OUTCOME_TO_FINDING

JSON = "application/json"
ENUMERATION_LIMIT = 500
MAX_DISTRIBUTIONS = 500  # read from one dataset's metadata


@dataclass(frozen=True)
class Answer:
    status: int
    document: object
    seqs: tuple
    response: object


EXACT_BYTES = 1024 * 1024  # the largest answer parsed with its decimals' text kept


class Adapter:
    """The contract: detect, capabilities, enumerate, dataset_page_url, metadata,
    distributions, query, data_dictionary, api_description. Plus `sql_probe` and
    `row_limit` for the layer 4 capability checks.

    Every method returns a `Got`. No method raises on portal content.
    """

    platform = ""
    internal_columns = frozenset()  # row keys the platform adds that are not columns of the table
    row_numbers = frozenset()  # row keys that number the table's rows, where an answer carries them
    marked_routes = None  # a pattern for the paths of the requests this adapter marks as ones that may need a login
    api_root = ""  # the path this platform's API lives under
    api_guide = ""  # how this platform's API is used, in this tool's own words: only what the adapter itself relies on
    auth_answer = staticmethod(www_authenticate_only)

    def __init__(self, fetcher):
        self.fetcher = fetcher
        self.base = str(fetcher.origin)

    # -- requests ---------------------------------------------------------

    def url(self, path: str, params=None) -> str:
        """A URL on the portal's origin. Path segments and values are encoded here."""
        query = "?" + urlencode(params, doseq=True) if params else ""
        return f"{self.base}{path}{query}"

    @staticmethod
    def segment(value: str) -> str:
        return quote(value, safe="")

    def get(self, url, *, purpose, marked=False, extra_safe=(), accept=JSON, **kwargs):
        return self.fetcher.fetch(url, purpose=purpose, accept=accept, extra_safe=extra_safe,
                                  auth_answer=self.auth_answer if marked else None, **kwargs)

    def get_json(self, url, *, purpose, marked=False, extra_safe=(), exact=False):
        """Fetch and parse. Returns (failure, answer): a Got when there was no
        usable response, otherwise an Answer whose document may be jsonio.INVALID."""
        result = self.get(url, purpose=purpose, marked=marked, extra_safe=extra_safe)
        failure = not_fetched(result)
        if failure is not None:
            return failure, None
        response = result.response
        seqs = tuple(result.seqs)
        if response.truncated or response.undecoded:
            return Got("error", detail="the response was larger than the size limit or could not be decoded",
                       seqs=seqs, status=response.status), None
        if exact and len(response.body) > EXACT_BYTES:
            return Got("error", detail="the response is larger than can be compared value for value", seqs=seqs,
                       status=response.status), None
        return None, Answer(response.status, jsonio.loads(response.body, exact=exact), seqs, response)

    def portal_text(self, value, bound: int = 240) -> str:
        """Free text from the portal that will be written (an error message):
        redacted whole, and only then cut to the bound."""
        if not isinstance(value, str):
            return ""
        return self.fetcher.redactor.text(jsonio.text(value, 100_000), limit=bound)

    def got(self, outcome, answer, value=None, detail="", reason=None) -> Got:
        return Got(outcome, value=value, detail=detail, reason=reason, seqs=answer.seqs, status=answer.status)

    # -- defaults ---------------------------------------------------------

    def capabilities(self) -> dict:
        raise NotImplementedError

    def marked(self, target) -> bool:
        """Whether a request target is one of the routes this adapter itself asks with the authentication mark."""
        return self.marked_routes is not None and self.marked_routes.match(target.split("?", 1)[0]) is not None

    def named(self, target) -> tuple:
        """The dataset or resource identifiers a marked route's target names: what a refusal there is a refusal of."""
        return ()

    def api_path(self, target) -> bool:
        # Read as robots.txt rules are matched: with percent escapes undone, so "/%61pi/1" is "/api/1".
        path = unquote(target.split("?", 1)[0])
        return bool(self.api_root) and (path == self.api_root or path.startswith(self.api_root + "/"))

    def api_guidance(self, until=None) -> Got:
        """The portal's own description of its API, as text, for showing to a model. One request, made as a
        task request is: the portal's origin, no redirect."""
        return Got("unsupported", detail="this platform publishes no description of its API")

    def distributions(self, dataset) -> tuple:
        return dataset.distributions


def not_fetched(result):
    """A Got for a fetch that gave no usable response, or None when it was fetched."""
    if result.outcome == "fetched":
        return None
    if result.outcome == "deadline":  # the run's end, where a task run set one: not a finding about the portal
        return Got("not-tested", detail="the run's time was up", reason="time", seqs=tuple(result.seqs))
    status, reason = OUTCOME_TO_FINDING[result.outcome]
    return Got(status, detail=result.detail, reason=reason, seqs=tuple(result.seqs),
               status=result.response.status if result.response else None)
