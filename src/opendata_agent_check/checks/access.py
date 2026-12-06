"""Layer 1: can this client reach the portal, and what does the portal say to agents."""

from . import from_fetch

# Tokens that AI crawlers and agents publish for robots.txt.
AI_TOKENS = (
    "GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "Claude-User", "Claude-SearchBot", "anthropic-ai",
    "PerplexityBot", "Perplexity-User", "Google-Extended", "CCBot", "Bytespider", "Amazonbot", "Applebot-Extended",
    "meta-externalagent", "cohere-ai", "DuckAssistBot", "MistralAI-User",
)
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
        delay = "" if asked is None else (f" It asks for {asked:g} s between requests; this run waited "
                                          f"{state.get('min_interval_seconds'):g} s.")
        results.add_finding("access.robots", 1, "pass", f"robots.txt was read: {robots}.{delay}",
                            evidence={"robots": robots, "group": state.get("robots_group"), "crawl_delay_seconds": asked},
                            requests=seqs)

    if home.outcome != "fetched":
        results.add_fetch_failure("access.home", 1, home, "The page at the target URL was not read")
        return
    response = home.response
    headers = response.headers
    results.add_finding(
        "access.home", 1, "pass" if 200 <= response.status < 300 else "fail",
        f"The page at the target URL answered {response.status} to a client that declares itself automated.",
        evidence={
            "status": response.status, "bytes": len(response.body), "truncated": response.truncated,
            "redirects": response.redirects, "final_url": fetcher.redactor.url(response.url),
            "content_type": fetcher.redactor.headers(headers).get("content-type"),
            "rate_limit_headers": ", ".join(name for name in _RATE_HEADERS if name in headers) or None,
            "edge_vendor_inferred": _edge_vendor(headers),
        },
        requests=home.seqs,
    )


def robots_agents(run) -> None:
    named = run.fetcher.robots_agents(run.fetcher.origin, AI_TOKENS)
    if named is None:
        state = run.fetcher.state_summary().get(str(run.fetcher.origin), {})
        # Not read because it could not be, or because the run was not allowed to ask at all.
        reason = "robots-unreachable" if state.get("robots") in ("unreachable", "refused") else "blocked"
        run.results.add_finding("access.robots-agents", 1, "not-tested", "robots.txt was not read, so what it says to AI "
                                "agents is unknown.", reason=reason)
        return
    answers = named
    named = sorted(token for token, (_, by_name) in answers.items() if by_name)
    blocked = sorted(token for token, (allowed, by_name) in answers.items() if by_name and not allowed)
    by_default = sorted(token for token, (allowed, by_name) in answers.items() if not by_name and not allowed)
    if blocked or by_default:
        parts = ([f"{len(blocked)} by name ({', '.join(blocked)})"] if blocked else []) + (
            [f"{len(by_default)} through its rules for every agent"] if by_default else [])
        summary = f"robots.txt disallows AI agent tokens from the home page: {'; '.join(parts)}."
    elif named:
        summary = f"robots.txt names {len(named)} AI agent token(s) and disallows none of the {len(answers)} checked from the home page."
    else:
        summary = f"robots.txt disallows none of the {len(answers)} AI agent tokens checked from the home page."
    run.results.add_finding("access.robots-agents", 1, "fail" if blocked or by_default else "pass", summary,
                            evidence={"named": ", ".join(named) or None, "disallowed": ", ".join(blocked) or None,
                                      "disallowed_by_default_rules": len(by_default), "tokens_checked": len(AI_TOKENS)})


# The API paths this tool requests on each platform ("x" stands for an identifier).
API_PATHS = {
    "dkan": ("/api/1", "/api/1/search", "/api/1/metastore/schemas/dataset/items/x", "/api/1/datastore/query/x",
             "/api/1/datastore/sql"),
    "ckan": ("/api/3/action/status_show", "/api/3/action/package_list", "/api/3/action/package_show",
             "/api/3/action/datastore_search", "/api/3/action/datastore_search_sql"),
}


def robots_api(run) -> None:
    """Whether robots.txt lets an agent use the data API: judged on the paths this
    tool requests, for this client and for the AI agent tokens. No request is made."""
    fetcher = run.fetcher
    if run.adapter is not None:
        platforms = [run.adapter.platform]
    elif run.options.platform != "auto":
        platforms = [run.options.platform]
    else:
        platforms = sorted(API_PATHS)
    if fetcher.robots_allows(fetcher.origin, "/") is None:
        state = fetcher.state_summary().get(str(fetcher.origin), {})
        reason = "robots-unreachable" if state.get("robots") in ("unreachable", "refused") else "blocked"
        run.results.add_finding("access.robots-api", 1, "not-tested", "robots.txt was not read, so what it says about the data "
                                "API is unknown.", reason=reason)
        return
    closed = {name: [path for path in API_PATHS[name] if not fetcher.robots_allows(fetcher.origin, path)] for name in platforms}
    shut_out = 0
    for token in AI_TOKENS:
        if all(any(not fetcher.robots_agents(fetcher.origin, (token,), path)[token][0] for path in API_PATHS[name])
               for name in platforms):
            shut_out += 1
    evidence = {"platforms_judged": ", ".join(platforms), "ai_tokens_disallowed": shut_out, "tokens_checked": len(AI_TOKENS),
                "paths_checked": sum(len(API_PATHS[name]) for name in platforms)}
    if all(closed[name] for name in platforms):
        listed = ", ".join(path for name in platforms for path in closed[name])[:300]
        evidence["this_client_allowed"] = False
        run.results.add_finding(
            "access.robots-api", 1, "fail", f"robots.txt disallows API paths to this client: {listed}. An agent that follows "
            "robots.txt cannot use them, and the checks that need them were not run.", evidence=evidence)
    elif run.adapter is None:
        # The API paths are open, but no platform answered on them: there is no API here to judge.
        run.results.add_finding("access.robots-api", 1, "not-applicable", "No supported platform was detected, so there is no "
                                "data API to judge robots.txt against.", evidence=evidence)
    elif shut_out:
        evidence["this_client_allowed"] = True
        run.results.add_finding(
            "access.robots-api", 1, "fail", f"robots.txt allows the API paths this tool uses to this client, but disallows one or "
            f"more of them to {shut_out} of the {len(AI_TOKENS)} AI agent tokens checked.", evidence=evidence)
    else:
        evidence["this_client_allowed"] = True
        run.results.add_finding("access.robots-api", 1, "pass", "robots.txt does not disallow the API paths this tool uses, to "
                                "this client or to the AI agent tokens checked.", evidence=evidence)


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
        run.results.add_fetch_failure("access.markdown", 1, result, "The page was not requested as Markdown")
        return
    response = result.response
    served = 200 <= response.status < 300 and response.headers.get("content-type", "").lower().startswith("text/markdown")
    run.results.add_finding(
        "access.markdown", 1, "pass" if served else "fail",
        "The page is served as Markdown when asked for it." if served else
        "The page is not served as Markdown when asked for it with Accept: text/markdown.",
        evidence={"status": response.status,
                  "content_type": run.fetcher.redactor.headers(response.headers).get("content-type")},
        requests=result.seqs)
