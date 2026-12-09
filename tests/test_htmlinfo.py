import json
import unittest

from opendata_agent_check import htmlinfo


def page(head="", body=""):
    return f"<!doctype html><html><head>{head}</head><body>{body}</body></html>".encode()


def ld(document):
    return f'<script type="application/ld+json">{json.dumps(document)}</script>'


class HtmlInfo(unittest.TestCase):
    def test_reads_title_description_text_and_links(self):
        info = htmlinfo.read(page('<title> Air   quality </title><meta name="Description" content="Hourly readings">',
                                  '<h1>Air quality</h1><p>Readings &amp; more</p><a href="/files/a.csv">CSV</a><a>no href</a>'))
        self.assertEqual((info["title"], info["description"]), ("Air quality", "Hourly readings"))
        self.assertEqual(info["text"], "Air quality Readings & more CSV no href")
        self.assertEqual(info["links"], ["/files/a.csv"])

    def test_text_a_browser_would_not_show_is_not_counted(self):
        info = htmlinfo.read(page("<style>body{color:red}</style>",
                                  "<script>var description = 'Hourly readings';</script><template>hidden</template>"
                                  "<noscript>Enable JavaScript</noscript><div id='root'></div>"))
        self.assertEqual(info["text"], "")

    def test_links_a_browser_would_not_show_are_not_counted(self):
        info = htmlinfo.read(page(body="<template><a href='/files/a.csv'>CSV</a></template><noscript><a href='/b'>b</a></noscript>"
                                       "<a href='/shown'>shown</a>"))
        self.assertEqual(info["links"], ["/shown"])

    def test_an_svg_title_is_not_the_page_title_and_unclosed_hidden_elements_end_with_their_parent(self):
        info = htmlinfo.read(page(body="<svg><title>icon</title></svg><div id='root'></div>"))
        self.assertEqual((info["title"], info["text"]), ("", ""))
        info = htmlinfo.read(page(body="<template><svg></template><p>shown after</p>"))
        self.assertEqual(info["text"], "shown after")

    def test_schema_org_dataset_is_found_in_its_usual_forms(self):
        for document in ({"@context": "https://schema.org", "@type": "Dataset", "name": "x"},
                         {"@type": ["Thing", "schema:Dataset"]},
                         [{"@type": "WebPage"}, {"@type": "http://schema.org/Dataset"}],
                         {"@graph": [{"@type": "Organization"}, {"@type": "schema:Dataset"}]}):
            self.assertTrue(htmlinfo.read(page(ld(document)))["json_ld_dataset"], document)

    def test_a_dataset_nested_in_another_node_is_found(self):
        for document in ({"@type": "WebPage", "mainEntity": {"@type": "Dataset", "name": "x"}},
                         {"@type": "DataCatalog", "dataset": [{"@type": "schema:Dataset"}]},
                         {"@type": "WebPage", "about": {"@type": "Thing", "subjectOf": {"@type": "Dataset"}}}):
            self.assertTrue(htmlinfo.read(page(ld(document)))["json_ld_dataset"], document)

    def test_other_json_ld_is_not_a_dataset(self):
        for document in ({"@type": "WebPage"}, {"@type": "DataCatalog"}, {"name": "Dataset"}, "Dataset", 5,
                         {"@type": {"Dataset": 1}}, {"@graph": "Dataset"}):
            info = htmlinfo.read(page(ld(document)))
            self.assertEqual((info["json_ld_dataset"], info["json_ld_blocks"], info["json_ld_invalid"]), (False, 1, 0), document)

    def test_broken_json_ld_is_counted_not_raised(self):
        info = htmlinfo.read(page('<script type="application/ld+json">{"@type": "Dataset"</script>' + ld({"@type": "Dataset"})))
        self.assertEqual((info["json_ld_blocks"], info["json_ld_invalid"], info["json_ld_dataset"]), (2, 1, True))

    def test_a_script_of_another_type_is_not_json_ld(self):
        info = htmlinfo.read(page('<script type="application/json">{"@type": "Dataset"}</script>'
                                  '<script>{"@type": "Dataset"}</script>'))
        self.assertEqual((info["json_ld_blocks"], info["json_ld_dataset"]), (0, False))

    def test_unmatched_end_tags_inside_deep_hidden_elements_cost_linear_time(self):
        import time

        def seconds(n):
            body = b"<svg>" * n + b"</p>" * n
            started = time.perf_counter()
            htmlinfo.read(body)
            return time.perf_counter() - started
        small, large = seconds(20000), seconds(80000)
        self.assertLess(large, max(small, 0.01) * 10)  # four times the input: about four times the work, not sixteen

    def test_hostile_markup_raises_nothing_and_is_bounded(self):
        deep = {"@graph": None}
        node = deep
        for _ in range(50):
            node["@graph"] = [{"@graph": None}]
            node = node["@graph"][0]
        node["@type"] = "Dataset"
        bodies = [b"", b"\xff\xfe<<<>>>", b"<a href=" * 5000, page(ld(deep)),
                  page(body="".join(f'<a href="/{n}">x</a>' for n in range(5000))),
                  page("".join(ld({"@type": "WebPage"}) for _ in range(100))), b"<script type='application/ld+json'>" + b"[" * 50000]
        for body in bodies:
            info = htmlinfo.read(body)
            self.assertLessEqual(len(info["links"]), htmlinfo.MAX_LINKS)
            self.assertLessEqual(info["json_ld_blocks"], htmlinfo.MAX_BLOCKS)
        self.assertFalse(htmlinfo.read(page(ld(deep)))["json_ld_dataset"])  # deeper than the tool looks


class ServiceLinks(unittest.TestCase):
    def test_links_in_markup_by_relation(self):
        body = page('<link rel="service-desc" href=""><link rel="stylesheet" href="/a.css"><link rel="Service-Desc alternate" href=" /api/1 ">',
                    '<a rel="service-desc">no target</a><a rel="service-doc" href="/docs">API</a><a href="/api/1">no relation</a>')
        self.assertEqual(htmlinfo.service_links(body), [("service-desc", "/api/1", "html"), ("service-doc", "/docs", "html")])

    def test_links_in_the_link_header(self):
        header = ('</style.css>; rel=preload, </api/1>; rel="service-desc"; type="application/json", '
                  '<https://docs.example/api>; title="a, b"; REL = service-doc, <>; rel=service-desc, </x>; rev=service-desc, '
                  '</not>; title="; rel=service-desc", </nor>; title="a \\" ; rel=service-desc ; \\""; rel=next, '
                  '</first>; rel=next; rel=service-desc')
        self.assertEqual(htmlinfo.service_links(b"", header),
                         [("service-desc", "/api/1", "header"), ("service-doc", "https://docs.example/api", "header")])

    def test_a_target_no_client_without_scripts_can_follow_is_not_a_link(self):
        body = page("", "".join(f'<a rel="service-desc" href="{target}">x</a>' for target in (
            "javascript:void(0)", " JavaScript:openApi()", "#", "#api", "data:text/html,x", "mailto:api@example.org", "",
            "/api/1", "api/openapi.json", "?format=openapi", "https://docs.example/api", "HTTP://docs.example/api", "//docs.example/api")))
        self.assertEqual([target for _, target, _ in htmlinfo.service_links(body)],
                         ["/api/1", "api/openapi.json", "?format=openapi", "https://docs.example/api", "HTTP://docs.example/api",
                          "//docs.example/api"])
        header = "<javascript:x()>; rel=service-desc, <#top>; rel=service-desc, </api/1>; rel=service-desc"
        self.assertEqual(htmlinfo.service_links(b"", header), [("service-desc", "/api/1", "header")])

    def test_a_target_is_read_as_a_browser_reads_it(self):
        page_url = "https://portal.example/"
        body = page("", "".join(f'<a rel="service-desc" href="{target}">x</a>' for target in (
            "jav&#9;ascript:alert(1)", "&#1;javascript:alert(1)", "java\nscript:alert(1)", "/#/api-docs", "./#api", "?#api",
            "https://portal.example/#/docs", "/docs#section", "/a b", " /api/1\t ", "?format=openapi#top")))
        self.assertEqual([target for _, target, _ in htmlinfo.service_links(body, "", page_url)],
                         ["/docs#section", "/api/1", "?format=openapi#top"])  # another query is another page
        self.assertEqual(htmlinfo.service_links(b"", "<\x01javascript:x()>; rel=service-desc, <\x01\x1f /api/1\x02>; rel=service-desc"),
                         [("service-desc", "/api/1", "header")])
        # Without the page's address a route of the page itself cannot be told from another page: it is kept.
        self.assertIn("/#/api-docs", [target for _, target, _ in htmlinfo.service_links(body)])
        self.assertEqual(htmlinfo.service_links(b"", "</#/docs>; rel=service-desc, <a> <b>; rel=service-desc, </ok#x>; rel=service-doc",
                                                page_url), [("service-doc", "/ok#x", "header")])

    def test_a_header_value_about_another_resource_and_one_that_was_cut(self):
        self.assertEqual(htmlinfo.service_links(b"", '</openapi.json>; rel="service-desc"; anchor="https://other.example/", '
                                                     '</mine>; rel=service-desc; Anchor'), [])
        # A quote or an angle bracket inside a token is an ordinary character: the next value is still read.
        self.assertEqual(htmlinfo.service_links(b"", '</a>; title=a"b, </b>; title=a<b, </api/1>; rel=service-desc'),
                         [("service-desc", "/api/1", "header")])
        self.assertEqual(htmlinfo.service_links(b"", r'</api/1>; rel="service\-desc"'), [("service-desc", "/api/1", "header")])
        # The value the cut falls in is not read as if it were whole.
        padding = "</x>; rel=next, " * 1021 + "</yyyyyyyyyyy>; rel=next, "
        cut = padding + "</o>; rel=service-description-extension"
        self.assertEqual((len(padding) + len("</o>; rel=service-desc"), htmlinfo.header_cut(cut)), (htmlinfo.MAX_LINK_HEADER, True))
        self.assertEqual(htmlinfo.service_links(b"", cut), [])
        whole = "</x>; rel=next, " * 1022 + "</o>; rel=service-desc"
        self.assertEqual((htmlinfo.header_cut(whole), htmlinfo.service_links(b"", whole)), (False, [("service-desc", "/o", "header")]))
        self.assertEqual((htmlinfo.header_cut(None), htmlinfo.header_cut("x" * htmlinfo.MAX_LINK_HEADER)), (False, False))

    def test_the_words_of_a_rel_are_split_as_html_splits_them(self):
        body = page("", '<a rel="service-desc\u00a0x" href="/nbsp">x</a><a rel="x\tservice-desc\nnext" href="/tab">x</a>')
        self.assertEqual(htmlinfo.service_links(body), [("service-desc", "/tab", "html")])
        self.assertEqual(htmlinfo.service_links(b"", '</a>; rel="service-desc\u00a0x", </b>; rel="next service-doc"'),
                         [("service-doc", "/b", "header")])

    def test_a_header_that_is_not_well_formed_names_nothing_it_did_not_mean_to(self):
        for header in ('</a>; title="</api>; rel=service-desc',            # a quoted string left open
                       '</a>; title=foo"</api>; rel=service-desc"',        # a quote opened mid-value
                       '</a>; title="x \\"</api>; rel=service-desc',       # an escaped quote, and the string left open
                       '</a; rel=service-desc',                             # a target left open
                       'rel=service-desc; </api>', '; rel=service-desc', '</api>', '</api>; rel', '</api>; rel=',
                       'x/api/1y; rel=service-desc', '/api/1; rel=service-desc',   # a target that is not in angle brackets
                       '</api>; rel="service-desc', "x" * 100000, "," * 100000, ";" * 100000, "<" * 100000, '"' * 100001):
            self.assertEqual(htmlinfo.service_links(b"", header), [], header[:60])
        # Past what is read of a header, nothing is found.
        late = "</x>; rel=next, " * 2000 + "</api>; rel=service-desc"
        self.assertGreater(len(late), htmlinfo.MAX_LINK_HEADER)
        self.assertEqual(htmlinfo.service_links(b"", late), [])
        self.assertEqual(htmlinfo.service_links(b"", late + ", </z>; rel=next"), [])  # nor is it found for not being last
        self.assertEqual(htmlinfo.service_links(b"", '</x>; rel=next , </api/1> ;rel = "service-desc" ;type="a;b,c"'),
                         [("service-desc", "/api/1", "header")])
        # A comma or a semicolon inside a target is part of the target.
        self.assertEqual(htmlinfo.service_links(b"", '<https://docs.example/a,b;rel=next>; rel=service-desc, </c>; rel=service-doc'),
                         [("service-desc", "https://docs.example/a,b;rel=next", "header"), ("service-doc", "/c", "header")])

    def test_a_link_in_a_template_is_not_on_the_page(self):
        body = page("", '<template><a rel="service-desc" href="/hidden">x</a><template></template>'
                        '<link rel="service-doc" href="/hidden2"></template><a rel="service-doc" href="/shown">x</a></template>')
        self.assertEqual(htmlinfo.service_links(body), [("service-doc", "/shown", "html")])

    def test_header_first_and_a_bounded_number(self):
        body = page("", "".join(f'<a rel="service-doc" href="/d{n}">x</a>' for n in range(50)))
        found = htmlinfo.service_links(body, '</api/1>; rel=service-desc')
        self.assertEqual((len(found), found[0], found[1]), (htmlinfo.MAX_SERVICE_LINKS, ("service-desc", "/api/1", "header"),
                                                             ("service-doc", "/d0", "html")))
        many = ", ".join(f"</h{n}>; rel=service-desc" for n in range(50))
        self.assertEqual(len(htmlinfo.service_links(b"", many)), htmlinfo.MAX_SERVICE_LINKS)

    def test_markup_that_is_not_markup(self):
        self.assertEqual(htmlinfo.service_links(b"\xff\xfe<link rel=service-desc href=/a><![", None), [("service-desc", "/a", "html")])
