import unittest

from opendata_agent_check.sample import choose


class Sample(unittest.TestCase):
    HANDLES = [f"dataset-{n:03d}" for n in range(200)]

    def test_same_seed_same_sample_whatever_the_input_order(self):
        first = choose(self.HANDLES, 5, "a")
        self.assertEqual(first, choose(list(reversed(self.HANDLES)), 5, "a"))
        self.assertEqual(len(set(first)), 5)
        self.assertTrue(set(first) <= set(self.HANDLES))

    def test_another_seed_gives_another_sample(self):
        self.assertNotEqual(choose(self.HANDLES, 5, "a"), choose(self.HANDLES, 5, "b"))

    def test_a_dataset_keeps_its_place_when_others_come_and_go(self):
        first = choose(self.HANDLES, 5, "a")
        without_one_other = [h for h in self.HANDLES if h != next(x for x in self.HANDLES if x not in first)]
        self.assertEqual(choose(without_one_other, 5, "a"), first)
        grown = choose(self.HANDLES + ["new-dataset"], 5, "a")
        self.assertGreaterEqual(len(set(grown) & set(first)), 4)

    def test_size_is_a_bound(self):
        self.assertEqual(choose(["a", "b"], 5), ("a", "b") if choose(["a", "b"], 5)[0] == "a" else ("b", "a"))
        self.assertEqual(len(choose(["a", "b"], 5)), 2)
        self.assertEqual(choose(self.HANDLES, 0), ())
        self.assertEqual(choose(["a", "a", "a"], 5), ("a",))

    def test_the_sample_is_not_the_first_n_in_order(self):
        self.assertNotEqual(choose(self.HANDLES, 5), tuple(self.HANDLES[:5]))
