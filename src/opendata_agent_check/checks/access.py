"""Layer 1: can this client reach the portal, and what does the portal say to agents."""

from . import from_fetch
from .. import htmlinfo, netpolicy
from ..redact import MARK
from ..results import OUTCOME_TO_FINDING

# Tokens that AI crawlers and agents publish for robots.txt, each with the kind of client its vendor says it is
# (docs/checks.md has the pages and the date read). Only a disallow to "user" is graded: an agent that fetches
# because a person asked, at that moment. "search" builds a search or answer index. "other" is training, a
# public corpus, or a token with no first-party page: where a page does not settle the kind, the token is here.
AI_AGENTS = (
    ("ChatGPT-User", "user"), ("Claude-User", "user"), ("Perplexity-User", "user"), ("MistralAI-User", "user"),
    ("meta-externalfetcher", "user"), ("Amzn-User", "user"),
    ("OAI-SearchBot", "search"), ("Claude-SearchBot", "search"), ("PerplexityBot", "search"), ("DuckAssistBot", "search"),
    ("GPTBot", "other"), ("ClaudeBot", "other"), ("Google-Extended", "other"), ("Applebot-Extended", "other"),
    ("meta-externalagent", "other"), ("Amazonbot", "other"), ("CCBot", "other"),
    ("anthropic-ai", "other"), ("Bytespider", "other"), ("cohere-ai", "other"),
)
AI_TOKENS = tuple(token for token, _ in AI_AGENTS)
AI_CLASS = dict(AI_AGENTS)
USER_TOKENS = tuple(token for token, kind in AI_AGENTS if kind == "user")
_KIND_WORDS = {"search": ("search indexer", "search indexers"), "other": ("other crawler", "other crawlers")}


def _by_kind(tokens) -> dict:
    """The tokens of each kind, sorted."""
    tokens = list(tokens)
    return {kind: sorted(token for token in tokens if AI_CLASS[token] == kind) for kind in ("user", "search", "other")}


def _ungraded(kinds) -> str:
    """What is disallowed to the kinds of agent that are counted and not graded, as a phrase; "" for none.
    Up to three of a kind are named: a summary is cut at a length, and evidence holds the rest."""
    parts = []
    for kind in ("search", "other"):
        found = kinds[kind]
        if found:
            parts.append(f"{len(found)} {_KIND_WORDS[kind][len(found) != 1]}" + (f" ({', '.join(found)})" if len(found) <= 3 else ""))
    return " and ".join(parts)
_RATE_HEADERS = ("ratelimit", "ratelimit-policy", "ratelimit-limit", "x-ratelimit-limit", "x-rate-limit-limit")
SMALL = 256 * 1024


def _edge_vendor(headers: dict):
    """A guess from response headers, reported as a guess."""
    server = headers.get("server", "").lower()
    via = headers.get("via", "").lower()
    if "cf-ray" in headers or "cloudflare" in server:
        return "cloudflare"
    if "x-amz-cf-id" in headers or "cloudfront" in via or "cloudfront" in server:
        return "cloudfront"
    if "akamai" in server or any(name.startswith("x-akamai") for name in headers):
        return "akamai"
    if "x-served-by" in headers and "x-timer" in headers or "fastly" in via:
        return "fastly"
    if "x-sucuri-id" in headers:
        return "sucuri"
    return None


def _page_read(run, response) -> tuple:
    """(what to call the page a response is of, a sentence on where it is, its URL as evidence). A redirect the
    run followed may have led off the target's origin, or out of the target's path on it: the page judged is
    then not the one at the target URL, and the finding says so, after what it found. Only an origin is named in
    the words: a path a redirect wrote may be a link that grants access, and stays in the evidence, where a
    path this run's redactor would change, as written or with its escapes undone, is not written at all."""
    redactor = run.fetcher.redactor
    origin, target = netpolicy.parse_url(response.url)
    path = target.split("?", 1)[0]
    final = redactor.url(response.url) if redactor.whole(path) == path else f"{origin}/{MARK}"
    if origin != run.fetcher.origin:
        return "The page the target URL redirects to", f" It is on {redactor.text(str(origin), limit=200)}, another origin.", final
    if netpolicy.under(netpolicy.base_path(run.target), target) is None:
        return "The page the target URL redirects to", " It is on the same origin, outside the target's path.", final
    return "The page at the target URL", "", final


def home_and_robots(run) -> None:
    fetcher, results = run.fetcher, run.results
    home = fetcher.fetch(run.target, purpose="home", accept="text/html, */*;q=0.1")
    state = fetcher.state_summary().get(str(fetcher.origin), {})
    robots = state.get("robots", "not-fetched")
    seqs = [entry["seq"] for entry in fetcher.log.entries if entry["purpose"] == "robots"]
    if robots == "refused":
        results.add_finding("access.robots", 1, "refused", "The portal refused the request for robots.txt.", requests=seqs)
    elif robots == "unreachable":
        results.add_finding("access.robots", 1, "fail", state.get("stop_detail") or "robots.txt could not be read.",
                            requests=seqs)
    elif robots == "not-fetched":
        results.add_finding("access.robots", 1, "not-tested", "robots.txt was not requested.", reason="blocked")
    else:
        asked = state.get("crawl_delay_seconds")
        delay = "" if asked is None else (f" It asks for {asked:g} s between requests; this run's interval is "
                                          f"{state.get('min_interval_seconds'):g} s.")
        said = {"rules": "robots.txt was read: it addresses this client, by name or as any agent (*).",
                "no-rules-for-this-client": "robots.txt was read: it does not address this client, so nothing is disallowed to it."}.get(
                    robots, f"robots.txt was read: {robots}.")  # "none (404)": there is no file, which disallows nothing
        results.add_finding("access.robots", 1, "pass", f"{said}{delay}",
                            evidence={"robots": robots, "group": state.get("robots_group"), "crawl_delay_seconds": asked},
                            requests=seqs)

    if home.outcome != "fetched":
        what = "The page at the target URL was not read" + _elsewhere(run, home)
        results.add_fetch_failure("access.home", 1, home, what)
        results.add_fetch_failure("access.api-link", 1, home, what)
        return
    response = home.response
    headers = response.headers
    subject, where, final = _page_read(run, response)
    results.add_finding(
        "access.home", 1, "pass" if 200 <= response.status < 300 else "fail",
        f"{subject} answered {response.status} to a client that declares itself automated.{where}",
        evidence={
            "status": response.status, "bytes": len(response.body), "truncated": response.truncated,
            "redirects": response.redirects, "final_url": final,
            "content_type": fetcher.redactor.headers(headers).get("content-type"),
            "rate_limit_headers": ", ".join(name for name in _RATE_HEADERS if name in headers) or None,
            "edge_vendor_inferred": _edge_vendor(headers),
        },
        requests=home.seqs,
    )
    api_link(run, home)


def api_link(run, home) -> None:
    """Does the page at the target URL, as served without JavaScript, say where the API is described?"""
    response = home.response
    subject, place, final = _page_read(run, response)
    if not 200 <= response.status < 300:
        run.results.add_finding("access.api-link", 1, "not-tested", f"{subject} answered {response.status}: "
                                f"it was not read for a link to an API description.{place}", reason="error",
                                evidence={"final_url": final}, requests=home.seqs)
        return
    header = response.headers.get("link", "")
    if response.undecoded and not htmlinfo.service_links(b"", header, response.url):
        run.results.add_finding("access.api-link", 1, "not-tested", f"{subject} came in a content coding this "
                                f"tool does not decode, so its markup was not read; its Link header names no API description.{place}",
                                reason="error", evidence={"final_url": final}, requests=home.seqs)
        return
    # Markup is read only from a page served as markup: a link written out in a text file is not a link.
    markup = response.body if _is_html(response) and not response.undecoded else b""
    links = htmlinfo.service_links(markup, header, response.url)
    rel, target, where = links[0] if links else (None, None, None)
    # A target is a URL a portal wrote: its fragment is dropped and its query values are, as for any URL kept.
    evidence = {"links": len(links), "truncated": response.truncated or htmlinfo.header_cut(header), "first_relation": rel,
                "first_in": where,
                "first_target": run.fetcher.redactor.url(target) if links else None, "final_url": final}
    # Cut short where a link could have been: markup (a page that is not markup has none), or a Link header.
    if not links and ((response.truncated and _is_html(response)) or htmlinfo.header_cut(header)):
        run.results.add_finding("access.api-link", 1, "not-tested", f"{subject}, or its Link header, was longer "
                                f"than this tool reads, and the part read carries no service-desc or service-doc link.{place}", reason="error",
                                evidence=evidence, requests=home.seqs)
        return
    if links:
        summary = (f"{subject} names an API description: {len(links)} link(s) with the relation "
                   f"service-desc or service-doc, readable without JavaScript.{place}")
    else:
        summary = (f"{subject} carries no service-desc or service-doc link, in its Link header or its "
                   f"markup: a client that starts there is not told where the API is described.{place}")
    run.results.add_finding("access.api-link", 1, "pass" if links else "fail", summary, evidence=evidence, requests=home.seqs)


def _elsewhere(run, result) -> str:
    """For a target whose redirect left the portal's origin: where it led, and the option that would let the run
    follow. The origin is a host a redirect named: written as any text of the portal's is."""
    if result.outcome != "off-origin" or result.last_origin is None:
        return ""
    origin = run.fetcher.redactor.text(str(result.last_origin), limit=200)
    return f" (it redirects to {origin}, another origin; --allow-origin {origin} would let this run read it)"


def robots_agents(run) -> None:
    # Judged on the page the run was given, which for a portal under a path is not the root of its host.
    # With its query: a rule can end at the path ("/data$") or reach into the query, and the page was asked for whole.
    path = netpolicy.parse_url(run.target)[1]
    named = run.fetcher.robots_agents(run.fetcher.origin, AI_TOKENS, path)
    if named is None:
        state = run.fetcher.state_summary().get(str(run.fetcher.origin), {})
        # Not read because it could not be, or because the run was not allowed to ask at all.
        reason = "robots-unreachable" if state.get("robots") in ("unreachable", "refused") else "blocked"
        run.results.add_finding("access.robots-agents", 1, "not-tested", "robots.txt was not read, so what it says to AI "
                                "agents is unknown.", reason=reason)
        return
    answers = named
    there, _ = run.fetcher.robots_file(run.fetcher.origin)
    unnamed_allowed = run.fetcher.robots_unnamed(run.fetcher.origin, path)
    named = sorted(token for token, (_, by_name) in answers.items() if by_name)
    blocked = sorted(token for token, (allowed, by_name) in answers.items() if by_name and not allowed)
    by_default = sorted(token for token, (allowed, by_name) in answers.items() if not by_name and not allowed)
    kinds = _by_kind(token for token, (allowed, _) in answers.items() if not allowed)
    by_name = _by_kind(blocked)
    if not there:
        # A missing file is said to be missing. Another answer in the 400s is read as no rules (RFC 9309), and said as that.
        said = str(run.fetcher.state_summary().get(str(run.fetcher.origin), {}).get("robots", ""))
        code = said[6:-1] if said.startswith("none (") and said.endswith(")") else ""
        status = "pass"
        summary = ("There is no robots.txt: no agent is asked to stay out." if code in ("404", "410") else
                   f"The request for robots.txt was answered {code or 'without a file'}, which is read as no rules: no agent is asked to stay out.")
    elif not unnamed_allowed:
        # Judged on the rule itself, not through the tokens: a file that names and allows every token checked
        # still shuts out every agent it does not name.
        status = "fail"
        summary = ("robots.txt's rules for agents it does not name disallow the home page: "
                   f"{len(by_default)} of the {len(answers)} AI agent tokens checked fall under them"
                   + (f", and {len(blocked)} more are disallowed by name ({', '.join(blocked)})" if blocked else "") + ".")
    elif kinds["user"]:
        status = "fail"
        summary = (f"robots.txt disallows {len(kinds['user'])} agent(s) acting for a user from the home page, by name "
                   f"({', '.join(kinds['user'])})." + (f" It also disallows {_ungraded(by_name)}." if _ungraded(by_name) else ""))
    elif blocked:
        status = "pass"
        summary = ("robots.txt disallows no agent acting for a user from the home page. "
                   f"It disallows {_ungraded(by_name)} by name: counted, not graded.")
    elif named:
        status = "pass"
        summary = f"robots.txt names {len(named)} AI agent token(s) and disallows none of the {len(answers)} checked from the home page."
    else:
        status = "pass"
        summary = f"robots.txt disallows none of the {len(answers)} AI agent tokens checked from the home page."
    run.results.add_finding("access.robots-agents", 1, status, summary,
                            evidence={"named": ", ".join(named) or None, "disallowed": ", ".join(blocked) or None,
                                      "disallowed_by_default_rules": len(by_default), "tokens_checked": len(AI_TOKENS),
                                      "unnamed_agents_allowed": bool(unnamed_allowed),
                                      "disallowed_user": ", ".join(kinds["user"]) or None,
                                      "disallowed_search": ", ".join(kinds["search"]) or None,
                                      "disallowed_other": ", ".join(kinds["other"]) or None})


# Request purposes that are calls to the portal's data API.
AT_PORTAL = "disallowed_to_this_client_at_portal"  # evidence of access.robots-api: of those, on the portal's own origin
MADE_DESPITE_ROBOTS = "made_despite_robots"  # evidence of access.robots-api: requests sent under --test-disallowed-api
API_PURPOSES = frozenset({"detect-dkan", "detect-ckan", "enumerate", "metadata", "datastore-query", "sql", "row-limit", "dictionary",
                          "dictionary-path"})
# What --test-disallowed-api waives: requests whose URL this tool builds, or that are exactly the route the API names.
# Not a link under the API that a publisher wrote to some other route there.
WAIVABLE = API_PURPOSES - {"dictionary-path"}
MAX_TARGETS = 300  # distinct API requests re-judged for the AI agent tokens; more than a default run makes
_PURPOSE_WORDS = {"detect-dkan": "the DKAN platform probe", "detect-ckan": "the CKAN platform probe",
                  "enumerate": "listing the catalogue", "metadata": "dataset metadata", "datastore-query": "datastore queries",
                  "sql": "the SQL endpoint", "row-limit": "the row limit", "dictionary": "data dictionaries",
                  "dictionary-path": "data dictionary links to other API routes"}


def _api_purposes(run):
    """The purposes of requests to this portal's API. Once a platform is detected, the probe for the other one is not one."""
    return API_PURPOSES - ({"detect-dkan", "detect-ckan"} - {f"detect-{run.adapter.platform}"} if run.adapter else set())


def _api_decisions(run):
    """(origin, purpose, target, allowed) for each request to this portal's API that robots.txt was asked about.
    Where the platform was found at the root after nothing under the target's path answered as one, the probes
    under that path were requests to no API of this portal: what robots.txt says of them is not said of it."""
    purposes, elsewhere = _api_purposes(run), run.judged_elsewhere
    for origin, place, purpose, target, allowed in run.fetcher.robots_decisions_placed():
        if purpose not in purposes:
            continue
        first, after = elsewhere.get(origin, (0, 0))
        if first <= place < after:
            continue  # by its place, not its path: a target of /api/ has probes that look like the root's own
        yield origin, purpose, target, allowed


def _shipped_rule(run, decisions) -> bool:
    """Whether a request this client was stopped from making, on the portal's own origin, was stopped by the rule
    CKAN ships: `Disallow: /api/` among the file's rules for agents it does not name (this client among them),
    which allow the root."""
    fetcher = run.fetcher
    origin = fetcher.origin
    state = fetcher.robots_file(origin)
    if state is None or not state[0] or state[1]:
        return False  # no file; or one that names this client, whose own group stopped it
    if fetcher.robots_unnamed(origin, "/") is not True:
        return False
    # This client is not named, so the rules for unnamed agents are the ones that stopped it: by which of them is asked.
    return any(not allowed and str(where) == str(origin) and fetcher.robots_unnamed_rule(origin, target) == "/api/"
               for (where, target), (_, allowed) in decisions.items())


def api_disallowed(run) -> bool:
    """Whether robots.txt stopped any API request this run set out to make to the portal's own origin."""
    fetcher = run.fetcher
    return any(allowed is False and str(origin) == str(fetcher.origin) for origin, purpose, target, allowed in _api_decisions(run))


def robots_api(run) -> None:
    """Whether robots.txt lets an agent use the data API. Judged on the API
    requests this run made or was stopped from making, exactly as they were
    built, so it is run last. No request is made here."""
    fetcher = run.fetcher
    if fetcher.robots_allows(fetcher.origin, "/") is None:
        state = fetcher.state_summary().get(str(fetcher.origin), {})
        reason = "robots-unreachable" if state.get("robots") in ("unreachable", "refused") else "blocked"
        run.results.add_finding("access.robots-api", 1, "not-tested", "robots.txt was not read, so what it says about the data "
                                "API is unknown.", reason=reason)
        return
    # Every origin the API requests reached: a redirect may have led to another one the operator allowed.
    # Once a platform is detected, the probe for the other one is not a request to this portal's API.
    purposes = _api_purposes(run)
    decisions, unread = {}, set()
    for origin, purpose, target, allowed in _api_decisions(run):
        if allowed is None:
            unread.add((origin, target))
        else:
            decisions.setdefault((origin, target), (purpose, allowed))
    stopped = [purpose for purpose, allowed in decisions.values() if not allowed]
    # A hop the tool would not make (another origin, plain http, past the redirect limit) went to a robots.txt that was never read.
    unmade = [entry["outcome"] for entry in fetcher.log.entries
              if entry["purpose"] in purposes and entry["outcome"] in ("off-origin", "blocked-url", "too-many-redirects")]
    evidence = {"api_requests_judged": len(decisions), "disallowed_to_this_client": len(stopped),
                "not_judged": len(unread) + len(unmade), "tokens_checked": len(AI_TOKENS),
                AT_PORTAL: sum(1 for (origin, _), (_, allowed) in decisions.items() if not allowed and str(origin) == str(fetcher.origin))}
    # Requests robots.txt disallows that were made all the same (--test-disallowed-api): counted as sent, whichever
    # of them this finding goes on to judge (a probe for the other platform is not one), and said whatever it finds.
    made = fetcher.robots_waived_sent
    if made:
        evidence[MADE_DESPITE_ROBOTS] = made
    waived = f" This run made {made} request(s) that robots.txt disallows, as asked (--test-disallowed-api)." if made else ""

    def add(status, summary, **more):
        run.results.add_finding("access.robots-api", 1, status, summary + ("" if status == "fail" and stopped else waived), **more)

    if not decisions and not unread and not unmade:
        add("not-tested", "The run did not get as far as an API request, so "
                                "robots.txt was not consulted about the API.", reason="error", evidence=evidence)
        return
    if stopped:
        # Named by what they were for, not by their paths: a path can be the portal's own text.
        kinds = ", ".join(dict.fromkeys(_PURPOSE_WORDS[purpose] for purpose in stopped))
        add(
            "fail", f"robots.txt disallowed {len(stopped)} of the {len(decisions)} API requests this run "
            f"set out to make ({kinds}). An agent that follows robots.txt cannot make them"
            + (f".{waived}" if made else ", and the checks that need them were not run.") + " The requests are in requests.jsonl."
            + (" The file's rules for agents it does not name disallow /api/, as the robots.txt CKAN ships does."
               if _shipped_rule(run, decisions) else ""), evidence=evidence)
        return
    # With no platform confirmed, the probe of a platform the operator named is still a known API request.
    named = run.adapter is None and run.probe_untested and run.options.platform != "auto"
    judged = list(decisions)[:MAX_TARGETS] if run.adapter is not None or named else []
    also = ""  # what is disallowed to the kinds of agent that are counted and not graded
    if judged:
        shut_out = set()
        for origin, target in judged:
            answers = fetcher.robots_agents(origin, AI_TOKENS, target) or {}
            shut_out |= {token for token, (allowed, _) in answers.items() if not allowed}
        kinds = _by_kind(shut_out)
        evidence.update(ai_tokens_disallowed=len(shut_out), user_tokens_disallowed=len(kinds["user"]),
                        search_tokens_disallowed=len(kinds["search"]), other_tokens_disallowed=len(kinds["other"]),
                        requests_judged_for_ai_tokens=len(judged))
        if _ungraded(kinds):
            also = f" It disallows one or more of them to {_ungraded(kinds)}: counted, not graded."
        if kinds["user"]:
            # Before anything that leaves the question open: a confirmed denial is a denial whatever else is unknown.
            add(
                "fail", "robots.txt did not stop this client's API requests, but disallows one or "
                f"more of the same requests to {len(kinds['user'])} of the {len(USER_TOKENS)} agents acting for a user that "
                f"were checked ({', '.join(kinds['user'])}).{also}", evidence=evidence)
            return
    # An API request to an origin whose robots.txt was not read (one a redirect led to, say), or a hop the
    # tool would not make, was never judged: without a confirmed denial, that leaves the question open.
    if unread:
        add("not-tested", f"{len(unread)} API request(s) went to an origin whose "
                                f"robots.txt was not read, so what it says about them is unknown.{also}",
                                reason="robots-unreachable", evidence=evidence)
    elif unmade:
        add("not-tested", f"{len(unmade)} API request(s) were redirected to a URL "
                                f"this run did not request, so robots.txt was not judged for where they led.{also}",
                                reason=OUTCOME_TO_FINDING[unmade[0]][1], evidence=evidence)
    elif run.adapter is None and run.probe_untested:
        add("not-tested", "robots.txt allows the platform probes, but one was "
                                f"refused or was not made, so the platform and its API requests are unknown.{also}",
                                reason=run.probe_untested, evidence=evidence)
    elif run.adapter is None:
        # The probes were allowed and made; nothing answered as a supported platform.
        add("not-applicable", "No supported platform was detected, so there is no "
                                "data API to judge robots.txt against.", evidence=evidence)
    elif len(judged) < len(decisions):
        # No denial among those judged is not "no denial".
        add(
            "not-tested", f"robots.txt allowed this client all {len(decisions)} API requests it set out to make. "
            f"Only the first {len(judged)} were judged for the AI agent tokens, with no denial to an agent acting for a user "
            f"among them; the rest were not.{also}",
            reason="budget", evidence=evidence)
    else:
        add("pass", f"robots.txt allowed all {len(decisions)} API requests this run "
                                f"set out to make, to this client and to the {len(USER_TOKENS)} agents acting for a user that "
                                f"were checked.{also}", evidence=evidence)


def _is_html(response) -> bool:
    return "html" in response.headers.get("content-type", "").lower() or response.body.lstrip()[:1] == b"<"


def llms_txt(run) -> None:
    result = run.fetcher.fetch(f"{run.fetcher.origin}/llms.txt", purpose="llms-txt", accept="text/plain, text/markdown;q=0.9",
                               max_bytes=SMALL)
    if result.outcome != "fetched":
        run.results.add_fetch_failure("access.llms-txt", 1, result, "llms.txt was not read")
        return
    response = result.response
    evidence = {"status": response.status, "bytes": len(response.body),
                "content_type": run.fetcher.redactor.headers(response.headers).get("content-type")}
    if not 200 <= response.status < 300:
        status, summary = "fail", f"There is no llms.txt (the portal answered {response.status})."
    elif _is_html(response):
        status, summary = "fail", "The portal answers /llms.txt with an HTML page and a success status (a soft 404), not a file."
    elif not response.body.strip():
        status, summary = "fail", "llms.txt is empty."
    else:
        status, summary = "pass", "llms.txt is served as a text file."
    run.results.add_finding("access.llms-txt", 1, status, summary, evidence=evidence, requests=result.seqs)


def markdown(run) -> None:
    result = run.fetcher.fetch(run.target, purpose="markdown", accept="text/markdown", max_bytes=SMALL)
    if result.outcome != "fetched":
        run.results.add_fetch_failure("access.markdown", 1, result, "The page was not requested as Markdown" + _elsewhere(run, result))
        return
    response = result.response
    served = 200 <= response.status < 300 and response.headers.get("content-type", "").lower().startswith("text/markdown")
    subject, where, final = _page_read(run, response)
    subject = "The page" if not where else subject
    run.results.add_finding(
        "access.markdown", 1, "pass" if served else "fail",
        (f"{subject} is served as Markdown when asked for it." if served else
         f"{subject} is not served as Markdown when asked for it with Accept: text/markdown.") + where,
        evidence={"status": response.status, "final_url": final,
                  "content_type": run.fetcher.redactor.headers(response.headers).get("content-type")},
        requests=result.seqs)
