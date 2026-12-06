import unittest

from opendata_agent_check import jsonio


class JsonIo(unittest.TestCase):
    def test_loads_never_raises_on_portal_content(self):
        deep = b"[" * 200000 + b"]" * 200000
        for body in (b"", b"{", b"\xff\xfe", deep, b'{"a": NaN', None, "text"):
            self.assertIs(jsonio.loads(body), jsonio.INVALID)
        self.assertEqual(jsonio.loads(b'\xef\xbb\xbf{"a": [1, null]}'), {"a": [1, None]})
        self.assertIsNone(jsonio.loads(b"null"))

    def test_loads_refuses_a_body_over_the_limit(self):
        self.assertIs(jsonio.loads(b"[1, 2, 3]", limit=5), jsonio.INVALID)
        self.assertEqual(jsonio.loads(b"[1, 2, 3]", limit=9), [1, 2, 3])

    def test_text_is_one_bounded_line(self):
        self.assertEqual(jsonio.text("  a\r\n\tb\x00c\x7f  "), "a b c")
        self.assertEqual(jsonio.text("x y " * 100, 10), "x y x y x")
        for value in (None, 5, ["a"], {"a": 1}, True):
            self.assertEqual(jsonio.text(value), "")

    def test_text_is_never_cut_inside_a_token(self):
        # A URL cut in the middle can leave its credentials looking like a host and a port.
        value = "a" * 20 + " https://user:hunter2secret@host.test/path trailing"
        for bound in range(21, len(value)):
            cut = jsonio.text(value, bound)
            self.assertTrue(cut == value[:len(cut)] and (cut.endswith(("/path", "a")) or cut == value[:bound]), (bound, cut))
            self.assertTrue("hunter2secret" not in cut or "@host.test/path" in cut, (bound, cut))
        self.assertEqual(jsonio.text("x" * 500, 10), "")  # one token longer than the bound is dropped, not cut
        self.assertEqual(jsonio.text("short", 10), "short")

    def test_text_drops_characters_that_drive_a_terminal_or_reorder_text(self):
        self.assertEqual(jsonio.text("a\x9b2Jb \u202eedoc\u202c \u200bz"), "a 2Jb edoc z")

    def test_a_url_with_white_space_or_controls_is_dropped(self):
        for value in ("https://a.test/x y", "https://a.test/x\n", " https://a.test/", "https://a.test/\x7f", "", None, 5, "x" * 8001):
            self.assertEqual(jsonio.url_text(value), "", repr(value)[:30])
        self.assertEqual(jsonio.url_text("https://a.test/x?y=1"), "https://a.test/x?y=1")

    def test_typed_getters_fall_back_on_the_wrong_type(self):
        self.assertEqual((jsonio.as_dict([1]), jsonio.as_dict({"a": 1})), ({}, {"a": 1}))
        self.assertEqual((jsonio.as_list({"a": 1}), jsonio.as_list([1])), ([], [1]))
        self.assertEqual([jsonio.as_int(v) for v in (7, "7", True, False, 7.0, "7.0", "-7", "٧", "9" * 16, None)],
                         [7, 7, None, None, None, None, None, None, None, None])
        self.assertEqual(jsonio.as_int("x", 3), 3)
