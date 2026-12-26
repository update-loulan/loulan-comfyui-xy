"""Run with python -m unittest discover -s tests from the extension directory."""

import unittest

from lora.plan import parse_weights, prompt_seed, split_prompts, variants


class TestPlan(unittest.TestCase):
    def test_decimal_range(self):
        self.assertEqual(parse_weights("0.4:1:0.1, .7, 0.70"), [.4, .5, .6, .7, .8, .9, 1])
        self.assertEqual(parse_weights("1 ：0.4： -0.2"), [1, .8, .6, .4])
        self.assertEqual(parse_weights("0:1:.3； .9，-0.1"), [0, .3, .6, .9, -.1])

    def test_bad_ranges(self):
        for text in ["", "0:1:0", "1:0:.1", "0:1", "1e-1", "NaN", "1.0000001", "101", "0:1:.000001"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_weights(text)

    def test_combinations(self):
        names = [r"test\a.safetensors", "b.safetensors"]
        picked = ["test/a.safetensors", *names]
        self.assertEqual(variants(picked, names, parse_weights("0,0,.5,1"), True),
                         [("", 0), (names[0], .5), (names[0], 1), (names[1], .5), (names[1], 1)])
        self.assertEqual(variants(names, names, [0], False), [("", 0)])
        self.assertEqual(len(variants(names, names, [1], False)), 2)
        for bad in [[], ["unknown"], "../other.safetensors"]:
            with self.assertRaises(ValueError):
                variants(bad, names, [1], True)

    def test_prompts(self):
        data = '{\n  "style": "still life"\n}'
        self.assertEqual(split_prompts(data, "single"), [data])
        self.assertEqual(split_prompts("a\nb\r\n --- \r\nc", "blocks"), ["a\nb", "c"])
        self.assertEqual(split_prompts("a\n\nb", "lines"), ["a", "b"])
        with self.assertRaises(ValueError):
            split_prompts(" \n---\n ", "blocks")

    def test_seeds(self):
        self.assertEqual(prompt_seed(42, "fixed", 2), 42)
        self.assertEqual(prompt_seed(42, "increment", 2), 43)
        self.assertEqual(prompt_seed(2**64-1, "increment", 2), 0)
