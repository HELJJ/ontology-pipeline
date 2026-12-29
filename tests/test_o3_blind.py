import unittest

from scripts.o3_blind_audit import inspect_item


class BlindScreen(unittest.TestCase):
    def test_checks(self):
        texts = {"a": "<td>样本</td><td>±8</td></tr><tr><td>乙</td>"}

        def check(quote, uid="a"):
            return inspect_item(
                {
                    "question": "数值？",
                    "answer": "±8",
                    "evidence": [{"id": uid, "quote": quote}],
                },
                texts,
            )

        self.assertEqual(check("±8"), [])
        self.assertEqual(check("样本 | ±8"), ["joined_cells"])
        self.assertEqual(check("±8 | 乙"), ["quote"])
        self.assertIn("numeric", check("8"))
        self.assertIn("foreign", check("±8", "x"))
        self.assertIn("empty", check(""))
        self.assertEqual(inspect_item(None, texts), ["shape"])
