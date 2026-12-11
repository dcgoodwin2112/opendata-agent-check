import socket
import unittest
from unittest import mock

from opendata_agent_check import netpolicy
from opendata_agent_check.netpolicy import AddressBlocked, Origin, UrlError, classify, parse_origin, parse_url, vet


class Origins(unittest.TestCase):
    def test_equivalent_spellings_are_one_origin(self):
        expected = Origin("https", "example.org", 443)
        for url in (
            "https://example.org",
            "https://example.org/",
            "https://example.org:443/x",
            "HTTPS://EXAMPLE.ORG./y?z=1",
            "https://user:pw@Example.Org:443/",
        ):
            self.assertEqual(parse_url(url)[0], expected, url)
        self.assertEqual(str(expected), "https://example.org")
        self.assertEqual(str(Origin("https", "example.org", 8443)), "https://example.org:8443")
        self.assertNotEqual(parse_url("https://example.org:8443/")[0], expected)
        self.assertNotEqual(parse_url("http://example.org/")[0], expected)

    def test_a_portal_url_holds_no_query_and_no_credential(self):
        from opendata_agent_check.netpolicy import portal_url

        for url in ("https://e.org/data/", "https://e.org", "https://e.org/@owner/x", "https://e.org/a%3Fb", "https://e.org/#?a=b",
                    "https://e.org/data/#user:pw@x", "https://e.org/a%40b"):
            self.assertEqual(portal_url(url), parse_url(url), url)
        for url in ("https://e.org/?a=b", "https://e.org/?", "https://e.org/data?x#y", "https://e.org?a"):
            with self.assertRaises(UrlError, msg=url) as caught:
                portal_url(url)
            self.assertTrue(str(caught.exception).startswith("the portal URL holds a query"), url)
        for url in ("https://user@e.org/", "https://user:hunter22@e.org/", "https://@e.org/", "https://us%65r:p%40ss@e.org/"):
            with self.assertRaises(UrlError, msg=url) as caught:
                portal_url(url)
            self.assertEqual(str(caught.exception), "the portal URL holds a user name or password: give the address without one. "
                                                    "This tool sends no credential", url)
        with self.assertRaises(UrlError) as caught:
            portal_url("https://user:hunter22@e.org/?token=hunter33")
        self.assertNotIn("hunter", str(caught.exception))
        with self.assertRaises(UrlError):
            portal_url("ftp://e.org/")  # what parse_url refuses is refused first

    def test_idna_and_ip_literals(self):
        self.assertEqual(parse_url("https://bücher.example/")[0].host, "xn--bcher-kva.example")
        self.assertEqual(parse_url("https://[2001:DB8:0:0::1]/")[0].host, "2001:db8::1")
        self.assertEqual(parse_url("https://[2001:db8::1]:8443/")[0].authority, "[2001:db8::1]:8443")
        self.assertEqual(parse_url("http://127.0.0.1:8080/")[0], Origin("http", "127.0.0.1", 8080))

    def test_target_keeps_path_and_query_and_drops_fragment_and_userinfo(self):
        self.assertEqual(parse_url("https://u:p@e.org/a b".replace(" ", "%20") + "?q=1&r=%2F#frag")[1], "/a%20b?q=1&r=%2F")
        self.assertEqual(parse_url("https://e.org")[1], "/")
        self.assertEqual(parse_url("https://e.org/café?x=é")[1], "/caf%C3%A9?x=%C3%A9")

    def test_rejected_urls(self):
        for url in (
            "ftp://example.org/",
            "file:///etc/passwd",
            "https:///nohost",
            "//example.org/",
            "https://example.org:99999/",
            "https://example.org:0/",
            "https://exa mple.org/",
            "https://example.org/a\r\nHost: evil",
            "https://example.org\\@evil.test/",
            "https://127.1/",
            "https://0x7f.0.0.1/",
            "https://2130706433/",
            "https://017700000001/",
            "https://example..org/",
            "https://-bad.example/",
            "https://[fe80::1%25eth0]/",
            "https://[::1/",
            "https://e.org/\udcff",
            "https://e.org/?q=\udcff",
            None,
        ):
            with self.assertRaises(UrlError, msg=repr(url)):
                parse_url(url)

    def test_parse_origin(self):
        self.assertEqual(parse_origin("https://files.example.org"), Origin("https", "files.example.org", 443))
        for bad in ("https://example.org/path", "https://example.org/?q=1", "https://u@example.org", "example.org"):
            with self.assertRaises(UrlError, msg=bad):
                parse_origin(bad)


class Addresses(unittest.TestCase):
    PUBLIC = ["93.184.216.34", "8.8.8.8", "2606:2800:220:1:248:1893:25c8:1946", "::ffff:8.8.8.8"]
    PRIVATE = [
        "127.0.0.1", "127.255.255.254", "10.0.0.5", "172.16.0.1", "172.31.255.255", "192.168.1.1",
        "169.254.169.254", "100.64.0.1", "0.0.0.1", "192.0.0.1", "192.0.2.1", "198.18.0.1",
        "198.51.100.1", "203.0.113.1", "240.0.0.1",
        "::1", "fe80::1", "fc00::1", "fd12:3456::1", "fec0::1", "2001:db8::1", "100::1",
        "64:ff9b:1::1",
        "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254",
        "2002:7f00:1::", "2002:808:808::", "64:ff9b::7f00:1", "64:ff9b::808:808", "2001:0:4136:e378:8000:63bf:3fff:fdd2",
    ]
    NEVER = ["0.0.0.0", "::", "224.0.0.1", "239.255.255.250", "ff02::1", "255.255.255.255", "::ffff:0.0.0.0", "::ffff:224.0.0.1",
             "64:ff9b::e000:1", "64:ff9b::", "2002:e000:1::", "2002:ffff:ffff::"]

    def test_table(self):
        for address in self.PUBLIC:
            self.assertEqual(classify(address), "public", address)
        for address in self.PRIVATE:
            self.assertEqual(classify(address), "private", address)
        for address in self.NEVER:
            self.assertEqual(classify(address), "never", address)

    def test_vet_public_only_by_default(self):
        self.assertEqual(vet(["93.184.216.34", "93.184.216.34", "8.8.8.8"], False), ["93.184.216.34", "8.8.8.8"])
        for address in self.PRIVATE + self.NEVER:
            with self.assertRaises(AddressBlocked, msg=address):
                vet([address], False)

    def test_one_private_candidate_refuses_the_whole_answer(self):
        for answer in (["93.184.216.34", "10.0.0.5"], ["10.0.0.5", "93.184.216.34"], ["8.8.8.8", "::1"]):
            with self.assertRaises(AddressBlocked):
                vet(answer, False)

    def test_allow_private_admits_private_but_not_never(self):
        self.assertEqual(vet(["127.0.0.1", "10.0.0.5"], True), ["127.0.0.1", "10.0.0.5"])
        for address in self.NEVER:
            with self.assertRaises(AddressBlocked, msg=address):
                vet([address], True)
        with self.assertRaises(AddressBlocked):
            vet(["127.0.0.1", "224.0.0.1"], True)

    def test_empty_and_non_address_answers(self):
        for answer in ([], ["localhost"], ["not-an-ip"], [None]):
            with self.assertRaises(AddressBlocked):
                vet(answer, True)


class Dial(unittest.TestCase):
    def test_dial_refuses_a_host_name_without_any_lookup(self):
        with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("lookup")):
            with self.assertRaises(ValueError):
                netpolicy.dial("localhost", 80, 1.0)

    def test_dial_connects_to_numeric_address(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("lookup")):
            sock = netpolicy.dial("127.0.0.1", server.getsockname()[1], 2.0)
        sock.close()


if __name__ == "__main__":
    unittest.main()


class DotSegments(unittest.TestCase):
    def test_paths_a_server_would_rewrite_are_not_requested(self):
        from opendata_agent_check.netpolicy import UrlError, parse_url
        for path in ("/files/../private/x.csv", "/./private/x.csv", "//private/x.csv", "/a/%2e%2e/private", "/a/%2E/b",
                     "/a/.%2e/b", "/a//b", "/..", "/a/..", "/files%2f..%2fprivate/x", "/%2Fprivate/x", "/files%5c..%5cprivate/x",
                     "/files/..;/private/x", "/files/.;x/private", "/a/%2e%2e;jsessionid=1/b",
                     "/files/..%3b/private/x", "/files/%2e%2e%3Bx/private"):
            with self.assertRaises(UrlError, msg=path):
                parse_url("https://portal.test" + path)
        for path in ("/", "/a/", "/a/b.csv", "/a/..b/c", "/a/b..", "/.well-known/x", "/a?next=/x/../y&u=//z", "/a;v=1/b", "/a?u=%2Fx"):
            self.assertEqual(parse_url("https://portal.test" + path)[1], path)
