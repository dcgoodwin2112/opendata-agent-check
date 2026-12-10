"""Layer 3: the dataset pages, as a client without JavaScript reads them."""

import re
from urllib.parse import urljoin, urlsplit

from .. import htmlinfo, netpolicy
from . import Item, add, from_fetch, share, unread

PAGE_BYTES = 2 * 1024 * 1024
_MATCH = 8  # words of the description looked for, in order, in the page text
_TAG = re.compile(r"<[^>]{0,500}>")
_LINK_TARGET = re.compile(r"\]\([^)\s]{0,2000}\)")


def _words(value: str) -> str:
    """Plain words, so a description written in Markdown or HTML still matches the page that renders it."""
    value = _TAG.sub(" ", value)
    value = _LINK_TARGET.sub("] ", value)
    return " ".join(re.findall(r"\w+", value.lower()))


def _is_distribution_link(href, page_url, targets, keys, base_path="") -> bool:
    """The link, resolved against the page, is a distribution's own URL, or its
    path has a distribution's identifier as a whole segment (a resource page).
    The segments of the path the portal is installed under are not read as identifiers: under "/data",
    a link to "/data/about" does not name a resource called "data"."""
    try:
        resolved = urljoin(page_url, href)
        path = urlsplit(resolved).path
    except ValueError:
        return False
    local = netpolicy.under(base_path, path)
    return resolved in targets or any(key in (path if local is None else local).split("/") for key in keys)


def dataset_pages(run) -> None:
    content, json_ld = [], []
    for sampled in run.sampled:
        key, dataset = sampled.label, sampled.dataset
        if dataset is None:
            untested = unread(sampled)
            content.append(untested)
            json_ld.append(untested)
            continue
        result = run.fetcher.fetch(run.adapter.dataset_page_url(dataset), purpose="dataset-page",
                                   accept="text/html, */*;q=0.1", max_bytes=PAGE_BYTES)
        if result.outcome != "fetched":
            item = from_fetch(key, result)
            content.append(item)
            json_ld.append(Item(key, item.status, item.detail, item.reason))
            continue
        response = result.response
        seqs = tuple(result.seqs)
        if not 200 <= response.status < 300:
            content.append(Item(key, "fail", f"the page answered {response.status}", seqs=seqs))
            json_ld.append(Item(key, "fail", f"the page answered {response.status}"))
            continue
        page = htmlinfo.read(response.body)
        visible = f" {_words(page['text'])} "
        wanted = " ".join(_words(dataset.description).split()[:_MATCH])
        wanted = f" {wanted} " if wanted else ""
        targets = [d.download_url or d.access_url for d in dataset.distributions if d.download_url or d.access_url]
        keys = [d.ref.key for d in dataset.distributions if d.ref.key]
        linked = sum(1 for href in page["links"] if _is_distribution_link(href, response.url, targets, keys, run.adapter.base_path))
        lacking = []
        if not page["title"]:
            lacking.append("a title")
        if wanted and wanted not in visible and wanted not in f" {_words(page['description'])} ":
            lacking.append("the dataset's description")
        if (targets or keys) and not linked:
            lacking.append("a link to a distribution")
        detail = f"{len(page['text'])} readable characters" + (f"; lacks {', '.join(lacking)}" if lacking else "")
        if response.truncated:
            detail += "; only the first part of the page was read"
        content.append(Item(key, "fail" if lacking else "pass", detail, seqs=seqs))
        if page["json_ld_dataset"]:
            json_ld.append(Item(key, "pass", "schema.org Dataset found"))
        elif page["json_ld_invalid"]:
            json_ld.append(Item(key, "fail", "the page has JSON-LD that cannot be parsed"))
        else:
            json_ld.append(Item(key, "fail", "no schema.org Dataset in the page" + (
                f" ({page['json_ld_blocks']} JSON-LD block(s) of another type)" if page["json_ld_blocks"] else "")))
    add(run, "pages.content", 3, content, f"{share(content)} sampled dataset pages show their title, description and a "
        "distribution link without JavaScript.")
    add(run, "pages.json-ld", 3, json_ld, f"{share(json_ld)} sampled dataset pages carry schema.org Dataset JSON-LD.")
