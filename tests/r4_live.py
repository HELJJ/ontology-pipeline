"""Shared isolated R4 live checks. Input is the approved R2 handoff only."""

import os
import tempfile
import uuid
from pathlib import Path

import httpx

from src.step1_ingest.path_b_rag.vector_store import HybridIndex, bm25

FACTORY = "src.step1_ingest.path_b_rag.embedder:create_embedder"


def check_sample(test, a, b, c, query):
    test.assertEqual([len(a), len(b), len(c)], [2, 1, 1])
    chunks = a + b + c
    test.assertEqual(len({x.document_sha256 for x in chunks}), 3)
    test.assertEqual(len({x.chunk_id for x in chunks}), 4)
    test.assertEqual(bm25(query, chunks, limit=1)[0].chunk.chunk_id, a[0].chunk_id)
    for x in (a[0], b[0], c[0]):
        test.assertEqual(bm25(x.text, chunks, limit=1)[0].chunk.chunk_id, x.chunk_id)


def check_live(test, a, b, c, query):
    from src.step1_ingest.path_b_rag.embedder import create_embedder

    if os.getenv("R4_LIVE") != "1" or os.getenv("R4_R3_FACTORY", FACTORY) != FACTORY:
        raise ValueError("Explicit R4_LIVE=1 and approved R3 factory required")
    check_sample(test, a, b, c, query)
    collection = "rag_v2_test_" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as directory:
        embedder = create_embedder(cache_path=Path(directory) / "tei.db", batch_size=2)
        test.assertEqual(embedder.dimension, 1024)

        def connect():
            return HybridIndex.on_230(
                Path(directory) / "trial.db",
                model=embedder.model,
                collection=collection,
            )

        index = connect()
        chunks = a + b + c
        vectors = embedder.embed([x.embed_text for x in chunks] + [query])
        test.assertEqual(len(vectors), 5)
        print("TEI 5 x 1024, requests", embedder.requests, flush=True)
        q = vectors[-1]
        with test.assertRaises(ValueError):
            index.upsert(a, vectors[:1])
        with test.assertRaises(ValueError):
            index.upsert(a + b, vectors[:3])

        print("R4 collection", collection, flush=True)
        test.assertIs(
            index._request(
                "PUT", body={"vectors": {"size": 1024, "distance": "Cosine"}}
            ),
            True,
        )
        try:

            def count(expected):
                test.assertEqual(
                    index._request("POST", "/points/count", {"exact": True})["count"],
                    expected,
                )

            index.upsert(a, vectors[:2])
            index.upsert(a, vectors[:2])
            index.upsert(b, vectors[2:3])
            index.upsert(c, vectors[3:4])
            index = connect()
            count(4)
            for i in (0, 2, 3):
                x = chunks[i]
                dense, lexical = index.search_branches(x.text, vectors[i])
                test.assertEqual(dense[0].chunk.chunk_id, x.chunk_id)
                test.assertGreater(dense[0].score, 0.999)
                test.assertEqual(lexical[0].chunk.chunk_id, x.chunk_id)
            print(
                "Reopen, idempotence and 3/3 self-retrieval on both branches passed",
                flush=True,
            )
            standard = a[0].document_sha256
            dense, lexical = index.search_branches(query, q, document_sha256=standard)
            test.assertEqual({h.chunk.chunk_id for h in dense}, {x.chunk_id for x in a})
            test.assertEqual(lexical[0].chunk.chunk_id, a[0].chunk_id)
            test.assertEqual(
                index.search(query, q, limit=1)[0].chunk.chunk_id, a[0].chunk_id
            )
            test.assertEqual(
                index.search(
                    query,
                    q,
                    limit=3,
                    document_sha256=standard,
                    report_digest=b[0].report_digest,
                ),
                [],
            )
            index.upsert(a[1:], vectors[1:2])
            count(3)
            index.recover(rebuild=True)
            test.assertEqual(
                {h.chunk.chunk_id for h in index.search(query, q, limit=4)},
                {x.chunk_id for x in chunks[1:]},
            )
            index.delete(standard)
            index.delete(standard)
            count(2)
            test.assertEqual(
                {h.chunk.chunk_id for h in connect().search(query, q, limit=4)},
                {x.chunk_id for x in b + c},
            )
            for x in b + c:
                index.delete(x.document_sha256)
            test.assertEqual(index.search(query, q, limit=1), [])
            count(0)
            print(
                "Exact ID, filters, replacement, rebuild, deletion passed, counts 4/3/2/0",
                flush=True,
            )
        finally:
            test.assertIs(index._request("DELETE"), True)
            with test.assertRaises(httpx.HTTPStatusError) as caught:
                index._request("GET")
            test.assertEqual(caught.exception.response.status_code, 404)
            print("Cleanup confirmed 404", flush=True)
