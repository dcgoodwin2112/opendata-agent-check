# Why each check is there

What every check passes on is in the [README](../README.md#checks). This page says why it matters and how strong the evidence is. Sources were opened on 6 December 2026.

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
| `access.robots-agents` | A portal may disallow AI agents by name while staying open to this tool. | **vendor documentation**: tokens are published by [OpenAI](https://developers.openai.com/api/docs/bots), [Anthropic](https://support.claude.com/en/articles/8896518-does-anthropic-crawl-data-from-the-web-and-how-can-site-owners-block-the-crawler), [Perplexity](https://docs.perplexity.ai/guides/bots), [Google](https://developers.google.com/crawling/docs/crawlers-fetchers/google-common-crawlers), [Common Crawl](https://commoncrawl.org/ccbot), [Apple](https://support.apple.com/en-us/119829), [Amazon](https://developer.amazon.com/amazonbot), [Meta](https://developers.facebook.com/docs/sharing/webmasters/web-crawlers/), [DuckDuckGo](https://duckduckgo.com/duckduckgo-help-pages/results/duckassistbot) and [Mistral](https://docs.mistral.ai/robots). No first-party page was found for `Bytespider` or `cohere-ai`. Limits: the list in `checks/access.py` is a snapshot; a disallow says what the portal asked, not what an agent does (OpenAI and Perplexity say their user-triggered fetchers may not follow `robots.txt`). |
| `access.robots-api` | An agent that follows `robots.txt` cannot use a data API the file disallows, however good the API is. | **standard**: RFC 9309. **observed**: CKAN 2.11.7 ships `Disallow: /api/` for every agent (seen on the CKAN project's demo site and on a stock install, 6 December 2026). Whether a given agent follows `robots.txt` for API calls is its vendor's choice. |
| `access.llms-txt` | A proposed entry point for language models. Reported because portals are asked about it, not because it is known to help. | **convention**: [llmstxt.org](https://llmstxt.org/) (September 2024). **measured**, against it: [Ahrefs](https://ahrefs.com/blog/llmstxt-study/) (June 2026; 137,210 domains) found about 97% of published files received no request; Google [says](https://developers.google.com/search/docs/fundamentals/ai-optimization-guide) Search does not use it. A `fail` here is weak evidence of anything. |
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

## On scores

Agent-readiness scores exist ([Cloudflare](https://blog.cloudflare.com/agent-readiness/), April 2026; [Lighthouse's agentic browsing audits](https://developer.chrome.com/docs/lighthouse/agentic-browsing/scoring), which give no weighted score). No published study was found, in either direction, testing whether such scores predict agent task success. This tool reports findings and no score for that reason.
