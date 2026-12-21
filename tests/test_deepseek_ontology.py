from unittest import TestCase
from unittest.mock import patch

import httpx

from scripts.deepseek_ontology import MODEL, URL, DeepSeek, LLMError
from src.ontology import abox, cq, tbox


class DeepSeekTests(TestCase):
    def test_once(self):
        for schema, content in [
            (cq.Response, '{"questions":[]}'),
            (
                tbox.Proposal,
                '{"synonyms":[],"hierarchy":[],"properties":[],"coverage":[]}',
            ),
            (abox.Response, '{"units":[]}'),
        ]:
            for status, finish, text in [
                (200, "stop", content),
                (307, "stop", content),
                (429, "stop", content),
                (500, "stop", content),
                (200, "length", content),
                (200, "stop", "{}"),
                (200, "stop", ""),
            ]:
                seen = []

                def send(
                    client,
                    url,
                    headers,
                    json,
                    seen=seen,
                    status=status,
                    finish=finish,
                    text=text,
                ):
                    seen.append(url)
                    self.assertFalse(client.trust_env or client.follow_redirects)
                    self.assertEqual(json["model"], MODEL)
                    self.assertEqual(json["thinking"], {"type": "disabled"})
                    self.assertEqual(json["response_format"], {"type": "json_object"})
                    self.assertIn("JSON", json["messages"][0]["content"])
                    return httpx.Response(
                        status,
                        json={
                            "choices": [
                                {"finish_reason": finish, "message": {"content": text}}
                            ]
                        },
                    )

                with patch.object(httpx.Client, "post", send):
                    client = DeepSeek(api_key="offline")
                    if status == 200 and finish == "stop" and text == content:
                        self.assertIsInstance(
                            client.generate("offline", schema), schema
                        )
                    else:
                        self.assertRaises(LLMError, client.generate, "offline", schema)
                self.assertEqual(seen, [URL])
