# Why each check is there

What every check passes on is in the [reference](reference.md#checks). This page says why it matters and how strong the evidence is. Sources were opened on 6 December 2026.

Evidence strength, strongest first:

| Label | Meaning |
|---|---|
| standard | an IETF or W3C specification, or an official requirement |
| measured | a published measurement of what agents or crawlers do; who measured and on what is stated |
| vendor documentation | a vendor describing its own product |
| guidance | advice with no measurement behind it |
| convention | a proposal some sites follow; no evidence that it changes agent behaviour |

None of these checks has been validated against agent task success. That is what layer 6 of `PLAN.md` is for.

## Layer 1: access

| Check | Why | Evidence |
|---|---|---|
| `access.robots`, `access.home` | An agent that honours `robots.txt` or is refused at the edge never reaches the data. | **standard**: [RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.html) (Proposed Standard, September 2022). The result describes this tool's client only. |
| `access.api-link` | A client that starts at the home page of a JavaScript front end is told nothing about the API unless the markup or the headers say where it is described. | **standard** for the relation: [RFC 8631](https://www.rfc-editor.org/rfc/rfc8631.html) (Informational, 2019). **No measurement** that agents follow it. A link counts only where a client without scripts can follow it (a path or an http(s) address, not `javascript:` or `#`). **The check reads more than the task test's model is shown:** it reads the `Link` header and up to 5 MB of markup; the fetch tool shows a model no header and the first 20,000 characters. Added on 9 December 2026 after one run of this tool's task test in which a model without guidance asked a fixture's home page 13 times and its API description never; whether the link changes that was then tried once ([validation-fixture.md](validation-fixture.md), one model, one fixture, 9 December 2026): the model followed the link in 52 of 56 trials, and no difference in its answers was seen that two unchanged runs do not also show. Tried again on 10 December 2026 with two fuller descriptions behind the link: followed in 49 to 52 of 56 trials; the most correct answers of ten runs (42 of 56) came with a short description shown whole, and a stock DKAN's own, cut before its paths, gave 34, within the unlinked runs (26 to 35). Neither passes the rule set beforehand for a difference. A `pass` says the description can be found, not that reading it helps. |
| `access.robots-agents` | A portal may ask AI agents to stay out, by name or by default, while staying open to this tool. What that means depends on the agent: one fetching because a person asked is what an "agent" is here; an indexer or a training crawler is a different matter, and many portals disallow those on purpose. | **vendor documentation**: tokens are published by [OpenAI](https://developers.openai.com/api/docs/bots), [Anthropic](https://support.claude.com/en/articles/8896518-does-anthropic-crawl-data-from-the-web-and-how-can-site-owners-block-the-crawler), [Perplexity](https://docs.perplexity.ai/guides/bots), [Google](https://developers.google.com/crawling/docs/crawlers-fetchers/google-common-crawlers), [Common Crawl](https://commoncrawl.org/ccbot), [Apple](https://support.apple.com/en-us/119829), [Amazon](https://developer.amazon.com/amazonbot), [Meta](https://developers.facebook.com/docs/sharing/webmasters/web-crawlers/), [DuckDuckGo](https://duckduckgo.com/duckduckgo-help-pages/results/duckassistbot) and [Mistral](https://docs.mistral.ai/robots), and Meta and Amazon on the pages cited for their crawlers. Each token's kind is its vendor's own description, read on 10 December 2026: **acting for a user** (graded): `ChatGPT-User`, `Claude-User`, `Perplexity-User`, `MistralAI-User`, `meta-externalfetcher`, `Amzn-User`; **search or answer index** (counted): `OAI-SearchBot`, `Claude-SearchBot`, `PerplexityBot`, `DuckAssistBot`; **other** (counted): `GPTBot`, `ClaudeBot`, `Google-Extended`, `Applebot-Extended`, `meta-externalagent`, `Amazonbot`, `CCBot`, and three with no first-party page or mention (`anthropic-ai`, `Bytespider`, `cohere-ai`). Where a page does not settle the kind (`CCBot`, `DuckAssistBot`, `Amazonbot`) the token is not graded. Limits: the list in `checks/access.py` is a snapshot. **A disallow says what the portal asked, not what an agent does:** OpenAI, Perplexity, Meta and Amazon say a fetch a user asked for may not follow `robots.txt`; Anthropic says its bots honour it and gives no exception; Mistral says the token governs where user requests may go. |
| `access.robots-api` | An agent that follows `robots.txt` cannot use a data API the file disallows, however good the API is. | **standard**: RFC 9309. **observed**: CKAN 2.11.7 ships `Disallow: /api/` for every agent (seen on the CKAN project's demo site and on a stock install, 6 December 2026). Whether a given agent follows `robots.txt` for API calls is its vendor's choice (see `access.robots-agents` for what each says). Graded as that check is: on this client and on the agents acting for a user. A stock CKAN still fails, whoever wrote the rule: the API is closed to an agent that follows the file, and this tool does not ask for what the file disallows. |
| `access.llms-txt` | A proposed entry point for language models. Reported because portals are asked about it, not because it is known to help. | **convention**: [llmstxt.org](https://llmstxt.org/) (September 2024). **measured**, against it: [Ahrefs](https://ahrefs.com/blog/llmstxt-study/) (June 2026; 137,210 domains) found about 97% of published files received no request; Google [says](https://developers.google.com/search/docs/fundamentals/ai-optimization-guide) Search does not use it. A `fail` here is weak evidence of anything. **One run of this tool's task test** ([validation-fixture.md](validation-fixture.md), one model, one fixture, 9 December 2026): with the file served, a model that had a fetch tool and a question asked for it in 0 of 112 trials. |
| `access.markdown` | Some coding agents ask for Markdown and get a smaller, cleaner page. | **vendor documentation**: [Cloudflare](https://blog.cloudflare.com/markdown-for-agents/) (February 2026). **measured**: [Checkly](https://www.checklyhq.com/blog/state-of-ai-agent-content-negotation/) (February 2026) saw 3 of 7 coding agents send `Accept: text/markdown`. No agent vendor documents it. |
| rate-limit headers (in `access.home`) | An agent can pace itself only if told the limit. | **convention**: an [Internet-Draft](https://datatracker.ietf.org/doc/draft-ietf-httpapi-ratelimit-headers/), not an RFC; current fields are `RateLimit` and `RateLimit-Policy`. Older `X-RateLimit-*` names are also looked for. |

## Layer 2: catalogue

| Check | Why | Evidence |
|---|---|---|
| `catalogue.native` | Listing and counting datasets is the first step of any task. | **guidance**: no measurement; it is a precondition for the other checks. |
| `catalogue.dcat-us`, `catalogue.dcat-us-fields` | A standard catalogue file lets an agent read the whole inventory in one request and in a shape it may already know. | **standard**, for US federal agencies: [DCAT-US 1.1](https://resources.data.gov/resources/dcat-us/) lists the required fields; [M-13-13 guidance](https://resources.data.gov/resources/m-13-13-guidance/) names `/data.json`. [DCAT-US 3.0](https://resources.data.gov/resources/dcat-us3/) is replacing 1.1; this tool checks 1.1 field presence only. For anyone else it is a convention. Not known to affect agents. |
| `catalogue.description`, `.licence`, `.modified`, `.distribution`, `.dictionary-link` | An agent choosing between datasets has only this metadata to go on. | **guidance**: required or expected by DCAT-US; no measurement of the effect on agents. |

## Layer 3: dataset pages

| Check | Why | Evidence |
|---|---|---|
| `pages.content` | Content that exists only after JavaScript runs is invisible to a client that does not run it. | **measured**: [Vercel and MERJ](https://vercel.com/blog/the-rise-of-the-ai-crawler) (December 2024) found OpenAI's and Anthropic's crawlers fetched but did not execute JavaScript, while Google's and Apple's rendered. Two years old; nothing was found for agents that drive a real browser. |
| `pages.json-ld` | Structured data is how dataset search engines index a page. | **vendor documentation**: [Google Dataset Search](https://developers.google.com/search/docs/appearance/structured-data/dataset) reads schema.org `Dataset` markup (and equivalent DCAT markup, which this check does not look for). Not known to affect AI agents. |

## Layer 4: data API

| Check | Why | Evidence |
|---|---|---|
| `api.platform`, `api.metadata`, `api.datastore`, `api.download` | Whether an agent can get from a dataset to its rows without a key. | **guidance**: preconditions; no measurement. |
| `api.description` | A machine-readable description tells an agent what it can call without guessing. | **guidance**: no measurement found. |
| `api.pagination`, row limit | An agent that cannot page, or cannot tell how many rows there are, gives partial answers without knowing. | **guidance**: no measurement found. |
| `api.error-names-columns` | An error that says what would have worked lets an agent correct itself. | **guidance**: [Anthropic, "Writing tools for agents"](https://www.anthropic.com/engineering/writing-tools-for-agents) (September 2025) recommends specific, actionable errors; it reports no measurement of this. |
| `api.sql` | SQL lets an agent aggregate on the server instead of downloading rows. | **guidance**: no measurement found. |
| `api.dictionary` | Column meanings are otherwise guessed from names. | **guidance**: no measurement found. |

## Layer 5: MCP server

What the protocol requires is taken from the Model Context Protocol specification (revisions 2025-03-26 to 2025-11-25) as read for `phases/phase-2.md` on 7 December 2026. What helps an agent is guidance: no measurement of MCP tool quality against agent task success was found.

| Check | Why | Evidence |
|---|---|---|
| `mcp.connect` | An agent's client cannot use a server it cannot complete the handshake with, or that asks for a credential it does not have. | **standard**: the specification's lifecycle (`initialize`, version negotiation). |
| `mcp.tools`, `mcp.input-schemas` | A tool without a well-formed name and input schema cannot be called reliably. | **standard**: the specification requires `name` and an object `inputSchema`. |
| `mcp.descriptions` | The description is what a model reads to decide whether and how to call a tool. | **guidance**: [Anthropic, "Writing tools for agents"](https://www.anthropic.com/engineering/writing-tools-for-agents) (September 2025). |
| `mcp.annotations`, `mcp.write-tools` | A client decides what needs a person's confirmation partly from a tool's read-only and destructive hints; a write tool offered without authentication is a risk to the portal. | **standard**: annotations are defined by the specification, which also says a client must treat them as untrusted. This tool grants nothing on them. |
| `mcp.profile` | Not a judgment of the server: whether it lists the tools a profile was written for, with the same input schemas. | The profile's own. |
| `mcp.search`, `mcp.dataset`, `mcp.schema`, `mcp.rows`, `mcp.sample`, `mcp.paging` | The route an agent takes from a question to rows: find a dataset, read its columns, query, page. A step that fails or returns something other than what was asked ends the route. | **guidance**: preconditions; no measurement. |
| `mcp.errors`, `mcp.error-names-columns` | An error that is reported as a success is acted on as data; one that says what would have worked lets an agent correct itself. | **standard** for the first (a tool's failure is `isError`); **guidance** for the second (as `api.error-names-columns`). |
| `mcp.consistent-total`, `mcp.consistent-fields`, `mcp.consistent-rows` | An MCP server is a second road to the same data. Where it and the portal's API disagree (a cache, a filter, another order), an agent gets another answer depending on the road. | **guidance**: no measurement found. Observed: the CKAN server caches its answers for up to an hour, by its own source. |
| `mcp.robots` | An agent that follows `robots.txt` would not use an endpoint the file disallows. | **standard**: RFC 9309, applied to a path it was not written for; evidence only. |

## Layer 6: the task test

Not a list of checks. Layers 1 to 5 report preconditions, on guidance and convention; whether they matter is whether a model answers questions about the portal's data correctly. Layer 6 measures that for one model, one portal and one set of questions, with the conditions asked in turn so that they can be compared: without tools, with a GET tool, with the same and a note on the API, and through an MCP server. Evidence: **measured, by the run itself**, and of nothing wider. How it works and what limits it: [tasks.md](tasks.md).

## On scores

Agent-readiness scores exist ([Cloudflare](https://blog.cloudflare.com/agent-readiness/), April 2026; [Lighthouse's agentic browsing audits](https://developer.chrome.com/docs/lighthouse/agentic-browsing/scoring), which give no weighted score). No published study was found, in either direction, testing whether such scores predict agent task success. This tool reports findings and no score for that reason.
