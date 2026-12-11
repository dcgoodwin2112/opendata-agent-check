"""One run: the order of work, and what the checks share."""

from dataclasses import dataclass, field

from . import checks, netpolicy
from .redact import MARK
from .adapters import ADAPTERS, DETECT_ORDER
from .checks import access, api, catalogue, mcp, pages
from .model import valid_key
from .sample import DEFAULT_SEED, DEFAULT_SIZE, MAX_DISTRIBUTIONS, choose

# Findings that need a platform, and those that also need sampled datasets.
PLATFORM_FINDINGS = (
    ("catalogue.native", 2), ("catalogue.dcat-us", 2), ("catalogue.dcat-us-fields", 2), ("api.description", 4))
SAMPLE_FINDINGS = (
    ("api.metadata", 4), ("catalogue.description", 2), ("catalogue.licence", 2), ("catalogue.modified", 2),
    ("catalogue.dictionary-link", 2), ("catalogue.distribution", 2), ("pages.content", 3), ("pages.json-ld", 3),
    ("api.datastore", 4), ("api.pagination", 4), ("api.error-names-columns", 4), ("api.sql", 4), ("api.dictionary", 4),
    ("api.download", 4))


@dataclass
class Options:
    platform: str = "auto"
    sample_size: int = DEFAULT_SIZE
    seed: str = DEFAULT_SEED
    saved_sample: list = None  # [{"key": ..., "distributions": [...]}] from an earlier run
    saved_base_path: str = ""  # the path the portal of that run was installed under
    validate: bool = False  # validate the DCAT-US export against its declared version's schema (the validate extra)


@dataclass
class Sampled:
    handle: str
    got: object  # the adapter's answer for the dataset's metadata
    missing: bool = False  # named by a saved sample and no longer there
    distributions: list = field(default_factory=list)  # the ones this run looks at
    missing_distributions: list = field(default_factory=list)
    requested: list = None  # the distribution keys a saved sample named

    @property
    def dataset(self):
        return self.got.value if self.got.ok else None

    @property
    def label(self) -> str:
        return self.dataset.ref.key if self.dataset is not None else self.handle


class Run:
    def __init__(self, fetcher, results, target, options=None):
        self.fetcher = fetcher
        self.results = results
        self.target = target
        self.options = options or Options()
        self.adapter = None
        netpolicy.portal_url(target)  # the fetcher's own target was held to this; so is the page this run asks for
        self.base_path = netpolicy.base_path(target)  # from the URL as given, never from where a redirect led
        self.probed_elsewhere = None  # a base path whose probes found no platform, when one was then found at the root
        self.judged_elsewhere = {}  # origin -> (from, to): the places in its robots decisions of those probes and their redirects
        self.probe_untested = None  # the reason, when a platform probe was refused or could not be made
        self.sampled = []
        self.queries = {}  # distribution label -> the adapter's answer to its first query
        self.dcat_us_first = None  # the answer under the portal's path, where the root of the host is still to be asked
        self.refused = set()  # keys of resources any direct API probe was refused: not asked of an MCP server

    # -- the order of work ------------------------------------------------

    def run(self) -> None:
        """robots.txt and the home page, platform detection, bounded enumeration, then everything else."""
        self._checks()
        # Whatever the portal checks found: listing an MCP server needs no platform and no sample.
        mcp.static(self)
        # After everything asked of the portal itself: a request to the root of its host, where the portal is not.
        catalogue.dcat_us_at_root(self)
        # Last, because it is judged on the API requests the checks above made. It makes none itself.
        access.robots_api(self)

    def prepare(self, sample=True) -> None:
        """What a task run needs of the portal and no more: robots.txt and the home page, the platform, and a
        sample where one is wanted (questions are drawn from one; asking them needs none)."""
        access.home_and_robots(self)
        self._detect()
        if self.adapter is not None and sample:
            self._sample(self.adapter.enumerate())

    def _checks(self) -> None:
        access.home_and_robots(self)
        detected = self._detect()
        if self.adapter is None:
            status, reason = (detected.outcome, detected.reason) if detected.outcome in ("refused", "not-tested") else (
                "not-tested", "no-platform")
            why = ("no supported platform was detected" if reason == "no-platform" else
                   f"the platform could not be detected ({detected.detail or reason or status})")
            self._untested(PLATFORM_FINDINGS + SAMPLE_FINDINGS, status, reason, why)
        else:
            listing = self.adapter.enumerate()
            catalogue.native(self, listing)
            self._sample(listing)
        access.robots_agents(self)
        access.llms_txt(self)
        access.markdown(self)
        if self.adapter is None:
            return
        catalogue.dcat_us(self)
        api.description(self)
        if not self.sampled:
            self._untested(SAMPLE_FINDINGS, "not-tested", "no-sample", "no dataset was sampled")
            return
        catalogue.metadata(self)
        pages.dataset_pages(self)
        api.datastore(self)
        api.pagination(self)
        api.error_names_columns(self)
        api.sql(self)
        # Last: the two that can need the most requests, so a short budget falls on them.
        api.dictionary(self)
        api.download(self)

    # -- steps ------------------------------------------------------------

    def _untested(self, findings, status, reason, why) -> None:
        for finding_id, layer in findings:
            self.results.add_finding(finding_id, layer, status, f"Not run: {why}.", reason=reason if status == "not-tested" else None)

    def _detect(self):
        forced = self.options.platform != "auto"
        got, seqs, untested = None, (), None
        # Under the path the operator gave, then at the root of the host: a target such as /home on a portal
        # installed at the root is that portal's page. The root is tried only where every probe under the path
        # was answered, and not as a platform: one that was not made (robots.txt, the budget) or that stopped
        # the origin leaves the path's own question open, and another installation at the root is not an answer to it.
        for base_path in dict.fromkeys((self.base_path, "")):
            answered, before = True, self.fetcher.robots_judged()
            for name in ((self.options.platform,) if forced else DETECT_ORDER):
                adapter = ADAPTERS[name](self.fetcher, base_path)
                got = adapter.detect()
                seqs += tuple(got.seqs)
                if got.outcome in ("refused", "not-tested") and untested is None:
                    untested = got
                if got.ok:
                    self.adapter = adapter
                    break
                answered = answered and got.status is not None  # a probe that was sent and answered
                state = self.fetcher.state_summary().get(str(self.fetcher.origin), {})
                if state.get("stopped") or got.reason == "budget":
                    answered = False
                    break  # nothing more can be asked of this origin
                # Otherwise the next probe is tried: robots.txt may disallow one probe's path and not the other's.
            if self.adapter is not None or not answered:
                break
            # What was asked under this path, every hop of it: requests to no API of the portal found after.
            given_up = {origin: (before.get(origin, 0), count) for origin, count in self.fetcher.robots_judged().items()}
        if self.adapter is not None and self.adapter.base_path != self.base_path:
            self.probed_elsewhere, self.judged_elsewhere = self.base_path, given_up
        if self.adapter is None:
            self.probe_untested = (untested.reason or "refused-earlier") if untested is not None else None
            # A probe that could not be made leaves the question open: that is not "no platform".
            item = checks.from_got("platform", untested or got)
            item = checks.Item(item.key, item.status, item.detail, item.reason, seqs)  # every probe that was made
            summary = ("The platform could not be detected: " + item.detail if item.status != "fail" else
                       "No supported platform was detected: the portal does not answer as " +
                       (self.options.platform.upper() if forced else "DKAN or CKAN") + ".")
            checks.add(self, "api.platform", 4, [item], summary)
            return untested or got
        value = got.value
        found, target_path = self.adapter.written_path, self.fetcher.redactor.whole(self.base_path)
        self.results.set_platform(value["platform"], value["version"], "named with --platform and confirmed" if forced else "detected",
                                  base_path=found)
        version = f" {value['version']}" if value["version"] else " (the portal does not expose its version)"
        # Said only where the target had a path: a portal at the root of its host reads as it always has.
        where = "" if not self.base_path else (
            f" It answers under {found}, the path of the target URL." if found else
            " It answers at the root of the host: nothing under the path of the target URL answered as a platform.")
        evidence = {"platform": value["platform"], "version": value["version"], "generator": value["generator"]}
        if self.base_path:
            evidence.update(base_path=found, target_path=target_path)
        checks.add(self, "api.platform", 4, [checks.Item("platform", "pass", seqs=seqs)],
                   f"The portal is {value['platform'].upper()}{version}.{where}", evidence=evidence)
        return got

    def _sample(self, listing) -> None:
        saved = self.options.saved_sample
        if saved is not None and (self.options.saved_base_path != self.adapter.written_path or self.adapter.written_path == MARK):
            # Before any identifier of that sample is asked for: the same keys on another installation are other datasets.
            raise netpolicy.UrlError("--same-sample: that run was of a portal under another path of this host")
        if saved is not None:
            wanted = [(entry["key"], entry["distributions"], entry.get("found", True)) for entry in saved]
        elif listing.ok:
            wanted = [(handle, None, False) for handle in choose(listing.value.handles, self.options.sample_size, self.options.seed)]
        else:
            wanted = []
        for handle, saved_distributions, found_before in wanted:
            got = self.adapter.metadata(handle)
            # Gone means the earlier run read it and the portal now says it is not there (404).
            sampled = Sampled(handle, got, missing=found_before and got.outcome == "error" and got.status == 404,
                              requested=saved_distributions)
            if got.ok:
                available = self.adapter.distributions(got.value)
                if saved_distributions is None:
                    sampled.distributions = list(available[:MAX_DISTRIBUTIONS])
                else:
                    by_key = {d.ref.key: d for d in available if d.ref.key}
                    sampled.distributions = [by_key[key] for key in saved_distributions if key in by_key]
                    sampled.missing_distributions = [key for key in saved_distributions if key not in by_key]
            self.sampled.append(sampled)
        self.results.set_sample(
            seed=self.options.seed, reused=saved is not None,
            enumerated=len(listing.value.handles) if listing.ok else None,
            truncated=listing.value.truncated if listing.ok else None,
            # A replay keeps every identifier it was asked for: what is missing today may be back.
            datasets=[{"key": s.label, "found": s.dataset is not None,
                       "distributions": list(s.requested) if s.requested is not None else
                       [d.ref.key for d in s.distributions if valid_key(d.ref.key)],
                       "missing_distributions": list(s.missing_distributions),
                       # Whether "distributions" is a selection (possibly empty) or simply unknown.
                       "distributions_recorded": s.requested is not None or s.dataset is not None,
                       "unmatched_distributions": sum(1 for d in s.distributions if not valid_key(d.ref.key))}
                      for s in self.sampled])
