import unittest

from opendata_agent_check.sse import EventTooLarge, Parser


def events(*chunks, max_event=1000):
    parser, out = Parser(max_event), []
    for chunk in chunks:
        out.extend(parser.feed(chunk))
    return out


class Framing(unittest.TestCase):
    def test_each_line_ending(self):
        for eol in (b"\n", b"\r\n", b"\r"):
            with self.subTest(eol=eol):
                stream = b"event: message" + eol + b"data: one" + eol + eol + b"data:two" + eol + eol
                self.assertEqual(events(stream), [b"one", b"two"])

    def test_line_endings_split_across_reads(self):
        self.assertEqual(events(b"data: one\r", b"\n\r", b"\ndata: two\r\n\r\n"), [b"one", b"two"])
        # A CR that ends a read is a line ending by itself; the next line is not swallowed.
        self.assertEqual(events(b"data: one\r", b"\r", b"data: two\r\r"), [b"one", b"two"])

    def test_data_lines_join_with_a_line_feed(self):
        self.assertEqual(events(b"data: {\ndata:  \"a\": 1\ndata: }\n\n"), [b"{\n \"a\": 1\n}"])

    def test_data_lines_join_whatever_the_line_ending(self):
        self.assertEqual(events(b"data: a\r\ndata: b\r\n\r\n"), [b"a\nb"])
        self.assertEqual(events(b"data: a\r", b"\ndata: b\r", b"\n\r", b"\n"), [b"a\nb"])

    def test_only_one_leading_space_is_dropped(self):
        self.assertEqual(events(b"data:  two\n\n"), [b" two"])

    def test_comments_and_other_fields_are_dropped(self):
        self.assertEqual(events(b": waiting\n\nid: 7\nretry: 5\n\nevent: x\ndatax: no\n\n"), [])

    def test_an_event_with_empty_data_is_dispatched_empty(self):
        self.assertEqual(events(b"id: 1\ndata:\n\n"), [b""])

    def test_an_event_cut_before_its_blank_line_is_never_yielded(self):
        self.assertEqual(events(b"data: one\n\ndata: two\n"), [b"one"])

    def test_data_over_the_bound_is_refused(self):
        self.assertEqual(events(b"data: " + b"x" * 10 + b"\n\n", max_event=10), [b"x" * 10])
        with self.assertRaises(EventTooLarge):
            events(b"data: " + b"x" * 11 + b"\n\n", max_event=10)
        with self.assertRaises(EventTooLarge):
            events(b"data: xxxxx\ndata: xxxxx\n", max_event=10)  # 5 + 1 + 5
        self.assertEqual(events(b"data: xxxxx\ndata: xxxx\n\n", max_event=10), [b"xxxxx\nxxxx"])

    def test_a_line_that_never_ends_is_refused(self):
        with self.assertRaises(EventTooLarge):
            events(b"x" * 27, max_event=10)
        self.assertEqual(events(b"x" * 26, max_event=10), [])

    def test_a_leading_byte_order_mark_is_dropped(self):
        bom = b"\xef\xbb\xbf"
        self.assertEqual(events(bom + b"data: one\n\n"), [b"one"])
        self.assertEqual(events(bom[:1], bom[1:2], bom[2:] + b"data: one\n\n"), [b"one"])
        # Only at the very start, and only a whole one.
        self.assertEqual(events(b"data: one\n\n" + bom + b"data: two\n\n"), [b"one"])
        self.assertEqual(events(bom[:2], b"data: one\n\n"), [])
        self.assertEqual(events(b"d", b"a", b"ta: one\n\n"), [b"one"])

    def test_any_split_of_a_stream_gives_the_same_events(self):
        import random

        rng = random.Random(20261207)
        pieces = [b"data: a", b"data:b", b"data", b": comment", b"event: x", b"id: 1", b"", b"", b"data:  two  ", b"\x00data: n",
                  b"data: \xff\xfe", b"retry: 5"]
        for _ in range(300):
            stream = b"".join(rng.choice(pieces) + rng.choice((b"\n", b"\r", b"\r\n")) for _ in range(rng.randrange(1, 30)))
            whole = events(stream)
            cuts = sorted(rng.randrange(len(stream) + 1) for _ in range(rng.randrange(0, 8)))
            split = [stream[a:b] for a, b in zip([0] + cuts, cuts + [len(stream)])]
            self.assertEqual(events(*split), whole, (stream, cuts))
            self.assertEqual(events(*[stream[i:i + 1] for i in range(len(stream))]), whole, stream)


if __name__ == "__main__":
    unittest.main()
