import json
import unittest
from urllib.parse import urlsplit

from opendata_agent_check.adapters import ADAPTERS, CkanAdapter, DkanAdapter
from opendata_agent_check.adapters.ckan import ckan_denied
from opendata_agent_check.model import Query, ResourceRef, valid_key

from . import fixtures
from .fixtures import BROKEN, DATASETS, send
from .support import Portal, make_fetcher

BASE = "https://portal.test"
BY_NAME = {d["name"]: d for d in DATASETS}


class Platform(unittest.TestCase):
    platform = None

    def setUp(self):
        self.portal = Portal(routes={})
        self.addCleanup(self.portal.close)
        self.rebuild()
        self.fetcher = make_fetcher(self.portal)
        self.adapter = ADAPTERS[self.platform](self.fetcher)

    def rebuild(self, **kwargs):
        """Serve the sample datasets as they are now."""
        build = fixtures.dkan_routes if self.platform == "dkan" else fixtures.ckan_routes
        self.portal.routes.update(build(BASE, **kwargs))
        self.served = {d["name"]: d for d in self.portal.routes["__datasets__"]}

    def handle(self, name):
        return BY_NAME[name]["id"] if self.platform == "dkan" else name

    def dataset(self, name):
        got = self.adapter.metadata(self.handle(name))
        self.assertEqual(got.outcome, "ok", got.detail)
        return got.value

    def api_paths(self):
        return [path for path in self.portal.paths() if path != "/robots.txt"]


class Contract:
    """The same assertions for both adapters: the platform-neutral contract."""

    def test_detect_names_the_platform(self):
        got = self.adapter.detect()
        self.assertEqual((got.outcome, got.value["platform"]), ("ok", self.platform))
        self.assertEqual(len(self.api_paths()), 1)

    def test_the_other_platform_is_not_detected(self):
        other = DkanAdapter if self.platform == "ckan" else CkanAdapter
        got = other(self.fetcher).detect()
        self.assertEqual(got.outcome, "unsupported")
        self.assertIsNone(got.value)

    def test_enumerate_lists_every_dataset_in_stable_order(self):
        got = self.adapter.enumerate()
        self.assertEqual(got.outcome, "ok")
        expected = sorted([self.handle(d["name"]) for d in DATASETS] + [BROKEN["id" if self.platform == "dkan" else "name"]])
        self.assertEqual(list(got.value.handles), expected)
        self.assertEqual((got.value.truncated, got.value.skipped, got.value.total), (False, 0, 7))
        self.assertTrue(all(valid_key(handle) for handle in got.value.handles))

    def test_enumeration_is_bounded_and_says_when_there_is_more(self):
        got = self.adapter.enumerate(limit=3)
        self.assertEqual((got.outcome, len(got.value.handles), got.value.truncated), ("ok", 3, True))

    def test_metadata_with_several_distributions(self):
        dataset = self.dataset("transit")
        self.assertEqual(dataset.ref.key, BY_NAME["transit"]["id"])
        self.assertEqual((dataset.title, dataset.modified[:10]), ("Transit ridership", "2026-11-20"))
        self.assertTrue(dataset.licence and dataset.description)
        self.assertEqual([d.ref.key for d in dataset.distributions], [r["id"] for r in BY_NAME["transit"]["resources"]])
        self.assertEqual([d.ref.index for d in dataset.distributions], [0, 1, 2, 3])
        first = dataset.distributions[0]
        self.assertEqual((first.media_type, first.format.lower(), first.download_url),
                         ("text/csv", "csv", self.served["transit"]["resources"][0]["url"]))
        self.assertEqual(self.adapter.distributions(dataset), dataset.distributions)

    def test_missing_fields_are_empty_not_invented(self):
        dataset = self.dataset("roads")
        self.assertEqual((dataset.description, dataset.licence), ("", ""))

    def test_query_returns_fields_rows_total_and_the_next_offset(self):
        resource = self.dataset("air-quality").distributions[0].ref
        got = self.adapter.query(Query(resource, limit=5))
        self.assertEqual(got.outcome, "ok", got.detail)
        rows = got.value
        self.assertEqual((rows.fields, len(rows.rows), rows.total, rows.next_offset, rows.limit_applied),
                         (("station", "reading", "taken"), 5, 7, 5, 5))
        second = self.adapter.query(Query(resource, limit=5, offset=5)).value
        self.assertEqual((len(second.rows), second.next_offset), (2, None))
        self.assertNotEqual(rows.rows[0]["station"], second.rows[0]["station"])

    def test_query_with_columns_and_an_equality_filter(self):
        resource = self.dataset("air-quality").distributions[0].ref
        got = self.adapter.query(Query(resource, columns=("station",), filters=(("station", "station-2"),)))
        self.assertEqual((got.outcome, got.value.total, got.value.rows[0]["station"]), ("ok", 1, "station-2"))
        self.assertEqual(set(got.value.rows[0]) - {"_id"}, {"station"})

    def test_a_200_without_a_list_of_rows_is_not_a_successful_query(self):
        resource = self.dataset("air-quality").distributions[0].ref
        path = next(p for p in self.portal.routes if p.endswith((f"/query/{resource.key}", "/datastore_search")))
        bodies = [{"message": "something went wrong"}, {"results": "x", "records": "x"}, {"results": None},
                  {"success": True, "result": {"records": "x"}}, {"success": True, "result": {"fields": []}}]
        for body in bodies:
            self.portal.routes[path] = fixtures.route(lambda query, body=body: (200, body))
            got = ADAPTERS[self.platform](make_fetcher(self.portal)).query(Query(resource))
            self.assertEqual((got.outcome, got.value), ("error", None), body)

    def test_no_more_rows_are_kept_than_were_asked_for(self):
        resource = self.dataset("air-quality").distributions[0].ref
        path = next(p for p in self.portal.routes if p.endswith((f"/query/{resource.key}", "/datastore_search")))
        rows = [{"station": f"s{n}"} for n in range(5000)]
        body = {"results": rows, "count": 5000, "success": True, "result": {"records": rows, "total": 5000, "fields": [{"id": "station"}]}}
        self.portal.routes[path] = fixtures.route(lambda query: (200, body))
        got = self.adapter.query(Query(resource, limit=5))
        self.assertEqual((got.outcome, len(got.value.rows)), ("ok", 5))

    def test_a_repeated_identifier_belongs_to_the_first_distribution_only(self):
        resources = [dict(r) for r in BY_NAME["transit"]["resources"]]
        resources[2]["id"] = resources[0]["id"]  # the third claims the first one's identifier, with another URL
        self.rebuild(datasets=[dict(BY_NAME["transit"], resources=resources)])
        dataset = ADAPTERS[self.platform](make_fetcher(self.portal)).metadata(self.handle("transit")).value
        self.assertEqual([d.ref.key for d in dataset.distributions], [resources[n]["id"] for n in (0, 1, 3)])
        self.assertEqual(dataset.skipped_distributions, 1)

    def test_field_names_are_kept_exactly(self):
        odd = "two  spaces"
        table = BY_NAME["air-quality"]["resources"][0]["table"]
        saved = dict(table)
        self.addCleanup(table.update, saved)
        table.update(fields=[odd], rows=[{odd: "v"}])
        self.rebuild()
        rows = self.adapter.query(Query(self.dataset("air-quality").distributions[0].ref)).value
        self.assertEqual(rows.fields, (odd,))
        self.assertEqual(rows.rows[0][rows.fields[0]], "v")

    def test_long_urls_are_kept_whole_or_dropped_never_cut(self):
        resource = BY_NAME["air-quality"]["resources"][0]
        for length, kept in ((3000, True), (9000, False)):
            long_url = f"{BASE}/files/x.csv?" + "a" * length + "&last=1"
            self.rebuild(datasets=[dict(BY_NAME["air-quality"], resources=[dict(resource, url_override=long_url)])])
            first = ADAPTERS[self.platform](make_fetcher(self.portal)).metadata(self.handle("air-quality")).value.distributions[0]
            self.assertEqual(first.download_url, long_url if kept else "", length)

    def test_download_only_resource_is_unsupported(self):
        resource = self.dataset("budget").distributions[1].ref
        got = self.adapter.query(Query(resource))
        self.assertEqual(got.outcome, "unsupported", got.detail)

    def test_empty_datastore_is_ok_with_no_rows(self):
        resource = self.dataset("parks").distributions[0].ref
        got = self.adapter.query(Query(resource))
        self.assertEqual((got.outcome, got.value.rows, got.value.total, got.value.next_offset), ("ok", (), 0, None))

    def test_failed_action_is_an_error_with_the_portals_message(self):
        got = self.adapter.metadata(BROKEN["id"] if self.platform == "dkan" else BROKEN["name"])
        self.assertEqual(got.outcome, "error")
        self.assertIsNone(got.value)
        self.assertTrue(got.detail and got.seqs)

    def test_wrong_column_is_an_error_and_does_not_stop_the_origin(self):
        resource = self.dataset("air-quality").distributions[0].ref
        got = self.adapter.query(Query(resource, columns=("oac_no_such_column",)))
        self.assertEqual(got.outcome, "error")
        self.assertIn(str(got.status), ("400", "409"))
        self.assertIsNone(self.fetcher.state_summary()[BASE]["stopped"])

    def test_locked_datastore_is_refused_for_that_resource_only(self):
        resource = self.dataset("permits").distributions[0].ref
        got = self.adapter.query(Query(resource))
        self.assertEqual((got.outcome, got.reason), ("refused", "auth-required"))
        again = self.adapter.query(Query(self.dataset("air-quality").distributions[0].ref))
        self.assertEqual(again.outcome, "ok")

    def test_reordered_distributions_keep_their_keys(self):
        before = {d.ref.key: d.title for d in self.dataset("transit").distributions}
        BY_NAME["transit"]["resources"].reverse()
        self.addCleanup(BY_NAME["transit"]["resources"].reverse)
        self.rebuild()
        fresh = ADAPTERS[self.platform](make_fetcher(self.portal))
        after = fresh.metadata(self.handle("transit")).value.distributions
        self.assertEqual({d.ref.key: d.title for d in after}, before)
        self.assertNotEqual([d.ref.key for d in after], list(before))

    def test_distribution_without_an_identifier_is_unmatched(self):
        self.break_identifiers()
        dataset = self.dataset("air-quality")
        self.assertEqual([d.ref.key for d in dataset.distributions], [None, None])
        self.assertIn("unmatched", dataset.distributions[1].ref.label)
        self.assertEqual(self.adapter.query(Query(dataset.distributions[0].ref)).outcome, "unsupported")
        self.assertEqual(self.adapter.sql_probe(dataset.distributions[0].ref).outcome, "not-tested")

    def test_identifiers_that_are_not_safe_are_never_requested(self):
        before = len(self.portal.hits)
        for handle in ("../../admin", "a/b", "a b", "", "x" * 101, "%2e%2e", None, 7, "a?b=c", "a#b", ".hidden", "a..b"):
            self.assertEqual(self.adapter.metadata(handle).outcome, "error", handle)
            ref = ResourceRef(handle, "d", 0)
            self.assertIn(self.adapter.query(Query(ref)).outcome, ("unsupported",), handle)
            self.assertEqual(self.adapter.sql_probe(ref).outcome, "not-tested", handle)
        for handle in ('x" OR 1=1 --', "a]; DROP", "a b", "tab\tle", "x'y", "a.b", "a;b"):
            self.assertEqual(self.adapter.sql_probe(ResourceRef(handle, "d", 0)).outcome, "not-tested", handle)
        self.assertEqual(len(self.portal.hits), before)

    def test_portal_content_of_the_wrong_type_raises_nothing(self):
        junk = [b"", b"null", b"[]", b"7", b'"text"', b"{", b'{"success": true}', b'{"success": true, "result": 5}',
                b'{"results": 5, "total": {}}', b'{"result": {"resources": "x", "id": 5}, "success": true}',
                b'{"distribution": "x", "identifier": []}', b'{"distribution": [1, null, {"data": 5}]}',
                b'{"results": {"a": null, "b": 5}, "total": "many"}', b"[" * 100000, b"\xff\xfe"]
        resource = self.dataset("air-quality").distributions[0].ref
        for body in junk:
            for path in list(self.portal.routes):
                if path.startswith("/api/"):
                    self.portal.routes[path] = (200, {"Content-Type": "application/json"}, body)
            adapter = ADAPTERS[self.platform](make_fetcher(self.portal))
            for call in (adapter.detect, adapter.enumerate, lambda: adapter.metadata(self.handle("transit")),
                         lambda: adapter.query(Query(resource)), lambda: adapter.sql_probe(resource), adapter.row_limit,
                         adapter.api_description):
                got = call()
                self.assertIn(got.outcome, ("ok", "unsupported", "error"), body[:30])

    def test_a_response_cut_at_the_size_limit_is_an_error_not_a_parse(self):
        from opendata_agent_check.fetcher import Limits
        adapter = ADAPTERS[self.platform](make_fetcher(self.portal, limits=Limits(max_bytes=40, hop_timeout=5, io_timeout=3)))
        for got in (adapter.enumerate(), adapter.metadata(self.handle("transit"))):
            self.assertEqual(got.outcome, "error")
            self.assertIn("size limit", got.detail)

    def test_no_usable_response_carries_the_fetch_reason(self):
        for path in list(self.portal.routes):
            if path.startswith("/api/"):
                self.portal.routes[path] = (429, {}, b"")
        got = self.adapter.enumerate()
        self.assertEqual((got.outcome, got.reason), ("refused", None))
        later = self.adapter.metadata(self.handle("transit"))
        self.assertEqual((later.outcome, later.reason), ("not-tested", "refused-earlier"))


class Dkan(Contract, Platform):
    platform = "dkan"

    def break_identifiers(self):
        item = f"/api/1/metastore/schemas/dataset/items/{BY_NAME['air-quality']['id']}"
        self.portal.routes[item] = fixtures.route(
            lambda query: (200, fixtures._dkan_dataset(self.served["air-quality"], BASE, references=False)))

    def test_api_description_is_the_portals_own_and_costs_no_second_request(self):
        self.adapter.detect()
        got = self.adapter.api_description()
        self.assertEqual((got.outcome, got.value["kind"], got.value["version"], got.value["paths"]), ("ok", "OpenAPI", "3.0.2", 5))
        self.assertEqual(self.api_paths(), ["/api/1"])
        self.assertEqual(self.adapter.detect().value["generator"], "Drupal 10")

    def test_an_api_description_that_is_not_dkans_is_not_detected(self):
        for document in ({"openapi": "3.0.2", "paths": {"/pets": {}}}, {"openapi": 3, "paths": {"/api/1/metastore/schemas": {}}},
                         {"paths": {"/api/1/metastore/schemas": {}}}, {"openapi": "3.0.2", "paths": ["/metastore/schemas"]}):
            self.portal.routes["/api/1"] = fixtures.route(lambda query, document=document: (200, document))
            self.assertEqual(DkanAdapter(make_fetcher(self.portal)).detect().outcome, "unsupported", document)

    def test_distribution_identifiers_are_validated(self):
        def item(query):
            document = fixtures._dkan_dataset(self.served["air-quality"], BASE)
            document["distribution"][0]["identifier"] = "../../admin"
            return 200, document
        self.portal.routes[f"/api/1/metastore/schemas/dataset/items/{BY_NAME['air-quality']['id']}"] = fixtures.route(item)
        dataset = self.dataset("air-quality")
        # An identifier the tool will not use: the distribution is left out and counted, not kept without a name.
        self.assertEqual([d.ref.key for d in dataset.distributions], [BY_NAME["air-quality"]["resources"][1]["id"]])
        self.assertEqual(dataset.skipped_distributions, 1)

    def test_a_data_dictionary_with_no_fields_is_an_error(self):
        first = self.dataset("air-quality").distributions[0]
        for body in ({"identifier": "d", "data": {"title": "t", "fields": []}}, {"data": "x"}, []):
            self.portal.routes[urlsplit(first.dictionary_url).path] = fixtures.route(lambda query, body=body: (200, body))
            self.assertEqual(DkanAdapter(make_fetcher(self.portal)).data_dictionary(first).outcome, "error", body)

    def test_an_error_is_redacted_whole_before_it_is_cut(self):
        item = f"/api/1/metastore/schemas/dataset/items/{BY_NAME['budget']['id']}"
        for pad in range(180, 236, 4):
            message = "x" * pad + ' failed: password="correct horse battery staple hunter2" for the datastore user'
            self.portal.routes[item] = fixtures.route(lambda query, message=message: fixtures._dkan_error(500, message))
            got = DkanAdapter(make_fetcher(self.portal)).metadata(BY_NAME["budget"]["id"])
            self.assertEqual(got.outcome, "error")
            for word in ("correct", "horse", "battery", "staple", "hunter2"):
                self.assertNotIn(word, got.detail, pad)

    def test_dataset_page_and_requests_use_the_identifier(self):
        dataset = self.dataset("budget")
        self.assertEqual(self.adapter.dataset_page_url(dataset), f"{BASE}/dataset/{BY_NAME['budget']['id']}")
        self.assertEqual(self.api_paths(), [f"/api/1/metastore/schemas/dataset/items/{BY_NAME['budget']['id']}?show-reference-ids="])

    def test_enumeration_pages_through_search_sorted_by_nid(self):
        many = [dict(DATASETS[0], id=fixtures._uuid(1000 + n)) for n in range(230)]
        self.portal.routes.update(fixtures.dkan_routes(BASE, datasets=many))
        got = self.adapter.enumerate()
        self.assertEqual((len(got.value.handles), got.value.total, got.value.truncated), (231, 231, False))
        self.assertEqual(self.api_paths(), [
            f"/api/1/search?page-size=100&page={n}&sort=nid&sort-order=asc&facets=false" for n in (1, 2, 3)])
        self.assertEqual(list(got.value.handles), sorted(got.value.handles))
        capped = ADAPTERS["dkan"](make_fetcher(self.portal)).enumerate(limit=200)
        self.assertEqual((len(capped.value.handles), capped.value.truncated), (200, True))

    def test_enumeration_never_sends_more_pages_than_the_limit_needs(self):
        # A portal that repeats one full page for ever: five requests for 500, no more.
        page = {f"dkan_dataset/same-{n}": {"identifier": f"same-{n}"} for n in range(100)}
        self.portal.routes["/api/1/search"] = fixtures.route(lambda query: (200, {"total": "100000", "results": page}))
        got = self.adapter.enumerate()
        self.assertEqual(len(self.api_paths()), 5)
        self.assertEqual((len(got.value.handles), got.value.truncated), (100, True))

    def test_truncation_counts_entries_not_only_usable_ones(self):
        entries = {"dkan_dataset/a": {"identifier": "a"}, "dkan_dataset/b": {"identifier": "b"}, "dkan_dataset/c": {"identifier": "../c"}}
        for total in (3, None, 2):  # 2: a total that understates what the page holds
            body = {"results": entries} if total is None else {"results": entries, "total": total}
            self.portal.routes["/api/1/search"] = fixtures.route(lambda query, body=body: (200, body))
            got = DkanAdapter(make_fetcher(self.portal)).enumerate(limit=2)
            self.assertEqual((got.value.handles, got.value.truncated, got.value.skipped), (("a", "b"), True, 0), total)

    def test_unsafe_identifiers_in_search_results_are_skipped_and_counted(self):
        self.portal.routes["/api/1/search"] = fixtures.route(lambda query: (200, {"total": 3, "results": {
            "dkan_dataset/good-1": {"identifier": "good-1"}, "dkan_dataset/../../x": {"identifier": "../../x"},
            "dkan_dataset/key-only": {"title": "no identifier inside"}}}))
        got = self.adapter.enumerate()
        self.assertEqual((got.value.handles, got.value.skipped), (("good-1", "key-only"), 1))

    def test_data_dictionary_is_read_from_the_linked_url(self):
        first, second = self.dataset("air-quality").distributions
        self.assertEqual(self.adapter.data_dictionary(first).value, {"fields": 3})
        self.assertEqual(self.adapter.data_dictionary(second).outcome, "unsupported")
        self.assertEqual(len([p for p in self.api_paths() if "data-dictionary" in p]), 1)

    def test_only_the_portals_own_dictionary_endpoint_may_ask_for_authentication(self):
        import dataclasses
        first = self.dataset("air-quality").distributions[0]
        challenge = (401, {"WWW-Authenticate": "Basic"}, b"")
        self.portal.routes["/admin/secret"] = challenge
        elsewhere = dataclasses.replace(first, dictionary_url=f"{BASE}/admin/secret")
        got = self.adapter.data_dictionary(elsewhere)
        self.assertEqual((got.outcome, got.reason, self.fetcher.state_summary()[BASE]["stopped"]), ("refused", None, "refused-earlier"))
        from urllib.parse import urlsplit as split
        self.portal.routes[split(first.dictionary_url).path] = challenge
        # The portal's own endpoint, however its origin is spelled.
        for url in (first.dictionary_url, first.dictionary_url.replace("portal.test", "PORTAL.test:443")):
            fresh = DkanAdapter(make_fetcher(self.portal))
            got = fresh.data_dictionary(dataclasses.replace(first, dictionary_url=url))
            self.assertEqual((got.outcome, got.reason, fresh.fetcher.state_summary()[BASE]["stopped"]),
                             ("refused", "auth-required", None), url)

    def test_data_dictionary_on_another_origin_is_not_requested(self):
        import dataclasses
        first = dataclasses.replace(self.dataset("air-quality").distributions[0],
                                    dictionary_url="https://elsewhere.test/dictionary.json")
        got = self.adapter.data_dictionary(first)
        self.assertEqual((got.outcome, got.reason), ("not-tested", "off-origin"))
        javascript = dataclasses.replace(first, dictionary_url="javascript:alert(1)")
        self.assertEqual(self.adapter.data_dictionary(javascript).reason, "blocked")

    def test_sql_probe_and_row_limit(self):
        resource = self.dataset("air-quality").distributions[0].ref
        self.assertEqual(self.adapter.sql_probe(resource).value, {"rows": 1})
        self.assertIn("query=%5BSELECT+%2A+FROM+" + resource.key + "%5D%5BLIMIT+1%5D%3B", self.portal.paths()[-1])
        self.assertEqual(self.adapter.row_limit().value, 500)

    def test_html_401_from_drupal_stops_the_origin(self):
        resource = self.dataset("permits").distributions[0].ref
        self.portal.routes[f"/api/1/datastore/query/{resource.key}"] = (
            401, {"WWW-Authenticate": 'Basic realm="x"', "Content-Type": "text/html"}, b"<html>Log in to access this page.</html>")
        self.assertEqual(self.adapter.query(Query(resource)).outcome, "refused")
        self.assertEqual(self.fetcher.state_summary()[BASE]["stopped"], "refused-earlier")

    def test_degraded_mode_retry_after_stops_the_origin(self):
        resource = self.dataset("air-quality").distributions[0].ref
        self.portal.routes[f"/api/1/datastore/query/{resource.key}"] = fixtures.route(
            lambda query: (503, {"message": "Datastore queries are temporarily limited."}, "application/json", {"Retry-After": "120"}))
        self.assertEqual(self.adapter.query(Query(resource)).outcome, "refused")
        self.assertEqual(self.adapter.metadata(self.handle("transit")).reason, "refused-earlier")


class Ckan(Contract, Platform):
    platform = "ckan"

    def break_identifiers(self):
        def package_show(query):
            package = fixtures._ckan_package(self.served["air-quality"])
            for resource in package["resources"]:
                del resource["id"]
            return fixtures._ckan_ok(package)
        self.portal.routes["/api/3/action/package_show"] = fixtures.route(package_show)

    def test_success_false_in_200_is_error(self):
        got = self.adapter.metadata(BROKEN["name"])
        self.assertEqual((got.outcome, got.status), ("error", 200))
        self.assertIn("Internal Server Error", got.detail)

    def test_detect_reports_the_version_only_in_its_own_form(self):
        self.assertEqual(self.adapter.detect().value["version"], "2.11.3")
        for version in ("<script>", "2.11.3 " + "x" * 50, None, 7):
            self.portal.routes["/api/3/action/status_show"] = fixtures.route(
                lambda query, version=version: fixtures._ckan_ok({"site_url": BASE, "ckan_version": version}))
            got = CkanAdapter(make_fetcher(self.portal)).detect()
            self.assertEqual((got.outcome, got.value["version"]), ("ok", None))

    def test_two_fixture_portals_do_not_share_state(self):
        first = fixtures.ckan_routes("https://one.test")
        fixtures.ckan_routes("https://two.test")
        package = json.loads(json.dumps(fixtures._ckan_package(first["__datasets__"][0])))
        self.assertTrue(package["resources"][0]["url"].startswith("https://one.test/"))

    def test_metadata_keys_by_package_id_and_pages_by_name(self):
        by_name = self.dataset("budget")
        by_id = self.adapter.metadata(BY_NAME["budget"]["id"]).value
        self.assertEqual(by_name, by_id)
        self.assertEqual((by_name.ref.key, by_name.ref.name), (BY_NAME["budget"]["id"], "budget"))
        self.assertEqual(self.adapter.dataset_page_url(by_name), f"{BASE}/dataset/budget")
        self.assertEqual([d.datastore_hint for d in by_name.distributions], [True, False])

    def test_a_package_without_a_usable_id_is_an_error(self):
        for bad in ("../../admin", None, 5, ""):
            def package_show(query, bad=bad):
                return fixtures._ckan_ok(dict(fixtures._ckan_package(self.served["budget"]), id=bad))
            self.portal.routes["/api/3/action/package_show"] = fixtures.route(package_show)
            got = CkanAdapter(make_fetcher(self.portal)).metadata("budget")
            self.assertEqual((got.outcome, got.value), ("error", None), bad)

    def test_resources_with_unusable_ids_are_left_out_and_counted(self):
        def package_show(query):
            package = fixtures._ckan_package(self.served["transit"])
            package["resources"][0]["id"] = "../../admin"
            package["resources"][2]["id"] = 7
            return fixtures._ckan_ok(package)
        self.portal.routes["/api/3/action/package_show"] = fixtures.route(package_show)
        dataset = self.dataset("transit")
        self.assertEqual([d.ref.key for d in dataset.distributions], [BY_NAME["transit"]["resources"][n]["id"] for n in (1, 3)])
        self.assertEqual(dataset.skipped_distributions, 2)

    def test_an_error_is_redacted_whole_before_it_is_cut(self):
        # A quoted credential that the cut would split is no longer recognisable as one value.
        for pad in range(180, 236, 4):
            message = "x" * pad + ' failed: password="correct horse battery staple hunter2" for the datastore user'
            self.portal.routes["/api/3/action/package_show"] = fixtures.route(
                lambda query, message=message: fixtures._ckan_error(409, "Validation Error", message))
            got = CkanAdapter(make_fetcher(self.portal)).metadata("budget")
            self.assertEqual(got.outcome, "error")
            for word in ("correct", "horse", "battery", "staple", "hunter2"):
                self.assertNotIn(word, got.detail, pad)

    def test_no_api_description_and_no_request_for_one(self):
        got = self.adapter.api_description()
        self.assertEqual(got.outcome, "unsupported")
        self.assertEqual(self.api_paths(), [])

    def test_dictionary_comes_from_the_datastore_fields(self):
        first, second = self.dataset("air-quality").distributions
        rows = self.adapter.query(Query(first.ref)).value
        self.assertEqual(self.adapter.data_dictionary(first, rows).value, {"fields": 3})
        plain = self.adapter.query(Query(second.ref)).value
        self.assertEqual(self.adapter.data_dictionary(second, plain).outcome, "unsupported")
        self.assertEqual(self.adapter.data_dictionary(first).outcome, "unsupported")

    def test_sql_disabled_is_unsupported_and_enabled_is_ok(self):
        resource = self.dataset("air-quality").distributions[0].ref
        self.assertEqual(self.adapter.sql_probe(resource).outcome, "unsupported")
        self.portal.routes.update(fixtures.ckan_routes(BASE, sql=True))
        self.assertEqual(self.adapter.sql_probe(resource).value, {"rows": 1})
        self.assertEqual(self.adapter.row_limit().outcome, "unsupported")

    def test_datastore_not_enabled_is_unsupported(self):
        resource = self.dataset("air-quality").distributions[0].ref
        self.portal.routes["/api/3/action/datastore_search"] = fixtures.route(
            lambda query: (400, "Bad request - Action name not known: datastore_search", fixtures.CKAN_JSON))
        self.assertEqual(self.adapter.query(Query(resource)).outcome, "unsupported")

    def test_denied_predicate_matches_only_ckans_envelope(self):
        denied = {"success": False, "error": {"__type": "Authorization Error", "message": "Access denied"}}
        self.assertTrue(ckan_denied(403, denied))
        for status, document in ((401, denied), (403, {"success": False, "error": {"__type": "Not Found Error"}}),
                                 (403, {"success": True, "error": denied["error"]}), (403, {"error": "x", "success": False}),
                                 (403, {})):
            self.assertFalse(ckan_denied(status, document))

    def test_truncation_is_detected_at_the_exact_boundary(self):
        names = [f"set-{n:03d}" for n in range(3)]
        self.portal.routes["/api/3/action/package_list"] = fixtures.route(
            lambda query: fixtures._ckan_ok(names[:int(query["limit"][0])]))
        exact = self.adapter.enumerate(limit=3).value
        self.assertEqual((len(exact.handles), exact.truncated, exact.total), (3, False, 3))
        more = self.adapter.enumerate(limit=2).value
        self.assertEqual((len(more.handles), more.truncated, more.total), (2, True, None))
        self.assertIn("/api/3/action/package_list?limit=3", self.portal.paths()[-1])


del Contract, Platform
