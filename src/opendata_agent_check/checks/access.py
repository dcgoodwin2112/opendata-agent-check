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
        results.add_finding("access.robots", 1, "pass", f"robots.txt was read: {robots}.",
                            evidence={"robots": robots, "group": state.get("robots_group")}, requests=seqs)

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
        run.results.add_finding("access.robots-agents", 1, "not-tested", "robots.txt was not read, so what it says to AI "
                                "agents is unknown.", reason="robots-unreachable")
        return
    blocked = sorted(token for token, allowed in named.items() if not allowed)
    if blocked:
        summary = f"robots.txt disallows {len(blocked)} AI agent token(s) from the home page: {', '.join(blocked)}."
    elif named:
        summary = f"robots.txt names {len(named)} AI agent token(s) and disallows none of them from the home page."
    else:
        summary = "robots.txt names no AI agent token, so none is disallowed by name."
    run.results.add_finding("access.robots-agents", 1, "fail" if blocked else "pass", summary,
                            evidence={"named": ", ".join(sorted(named)) or None, "disallowed": ", ".join(blocked) or None,
                                      "tokens_checked": len(AI_TOKENS)})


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
