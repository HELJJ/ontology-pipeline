import json
from pathlib import Path
import tempfile
import unittest

from collect import project, digest
from replay import check, compare, replay
from crosscheck import audit, ROOT


def rows(name):
    return [json.loads(line) for line in (ROOT / "paper01" / name).read_bytes().splitlines()]


class Probe(unittest.TestCase):
    def setUp(self):
        self.tx = rows("send.jsonl")
        # Synthetic control only. Never write to the frozen directory.
        self.rx = [r for r in rows("receive.jsonl") if r["kind"] not in ("unknown", "error")]
        self.fix()

    def fix(self):
        for i, r in enumerate(self.rx, 1):
            r["seq"] = i

    def issue(self, code):
        self.fix()
        self.assertIn(code, check(self.tx, self.rx)["client_issues"])

    def test_independent(self):
        audit()
        self.assertTrue(compare(ROOT / "paper01"))

    def test_clean_client_still_unverified(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            for name, records in (("send", self.tx), ("receive", self.rx)):
                (folder / (name + ".jsonl")).write_bytes(
                    b"".join(json.dumps(r).encode() + b"\n" for r in records))
            result = replay(folder)
            self.assertEqual(result["client_issues"], [])
            self.assertFalse(result["verified"])
            self.assertIsNone(result["provider_attempts"])
            result["verified"] = True
            (folder / "summary.json").write_text(json.dumps(result))
            self.assertFalse(compare(folder))
            p = folder / "receive.jsonl"
            p.write_bytes(p.read_bytes()[:-3])
            self.assertEqual(replay(folder)["client_issues"], ["invalid_journal"])

    def test_prefixes(self):
        for i in range(1, len(self.rx)):
            self.assertIn("incomplete", check(self.tx, self.rx[:i])["client_issues"])

    def test_missing_done(self):
        del self.rx[10]
        self.issue("incomplete")

    def test_duplicate_reconnect(self):
        self.rx[10:10] = [dict(self.rx[8]), dict(self.rx[9])]
        self.issue("duplicate_or_tool")

    def test_stream_switch(self):
        self.rx[10]["turn"] = digest("new")
        self.issue("turn")

    def test_error_zero_exit(self):
        self.rx.insert(8, rows("receive.jsonl")[14])
        self.issue("cli_error")
        self.assertEqual(check(self.tx, self.rx)["retry_notices"], 1)

    def test_tool(self):
        for kind in ("commandExecution", "mcpToolCall", "webSearch", "fileChange"):
            row = project(dict(method="item/started", params=dict(item=dict(type=kind, id="x"))))
            self.assertEqual(row["type"], "blocked")
        self.rx.insert(8, dict(self.rx[8], type="blocked", item=digest("x")))
        self.issue("duplicate_or_tool")

    def test_two_replies_keep_first(self):
        other = [dict(r, item=digest("new")) for r in self.rx[8:11]]
        other[-1].update(text=digest("other"), assembled=digest("other"))
        self.rx[11:11] = other
        self.issue("cardinality")
        self.assertEqual(check(self.tx, self.rx)["first_complete_sha256"], self.rx[10]["text"])

    def test_text_change(self):
        self.rx[10]["assembled"] = digest("other")
        self.issue("text")
        self.assertIsNone(check(self.tx, self.rx)["first_complete_sha256"])

    def test_duplicate_turn(self):
        self.rx.insert(6, dict(self.rx[5]))
        self.issue("unexpected_event")

    def test_missing_send(self):
        del self.tx[8]
        self.issue("dispatch_count")
        self.assertEqual(check(self.tx, self.rx)["client_intents"], 0)

    def test_extra_attempt(self):
        self.tx[10:10] = [dict(self.tx[8], attempt="extra"), dict(self.tx[9])]
        self.issue("attempt")
        self.assertEqual(check(self.tx, self.rx)["client_intents"], 2)

    def test_privacy(self):
        sentinel = "private-canary"
        for msg in [dict(method=sentinel, params={}),
                    dict(method="error", params=dict(error=dict(message=sentinel))),
                    dict(method="item/agentMessage/delta", params=dict(delta=sentinel)),
                    dict(method="item/completed", params=dict(item=dict(
                        id=sentinel, type="agentMessage", text=sentinel)))]:
            self.assertNotIn(sentinel, json.dumps(project(msg)))

    def test_nonfinal(self):
        self.rx[10]["final"] = False
        self.issue("text")

    def test_failed_turn(self):
        self.rx[-2]["ok"] = False
        self.issue("incomplete")

    def test_gap(self):
        self.rx[8]["seq"] += 1
        self.assertIn("journal_gap", check(self.tx, self.rx)["client_issues"])


if __name__ == "__main__":
    unittest.main()
