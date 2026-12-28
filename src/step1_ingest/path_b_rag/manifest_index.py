"""Generation-bound lexical index using the frozen 41-CQ tokenizer and BM25."""

import json
import math
import re
from collections import Counter

from src.step1_ingest.processing.partial_gate import fold


def grams(text):
    return Counter(
        term[i : i + 2]
        for term in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", fold(text).lower())
        for i in range(len(term) - 1)
    )


def probe_field(chunks, field="text"):
    terms = [grams(c[field]) for c in chunks]
    avg = sum(t.total() for t in terms) / len(terms)
    df = Counter(w for t in terms for w in t)

    def top(q):
        query = grams(q)
        ranked = []
        for c, t in zip(chunks, terms, strict=True):
            k = 1.2 * (0.25 + 0.75 * t.total() / avg)
            score = sum(
                math.log(1 + (len(chunks) - df[w] + 0.5) / (df[w] + 0.5))
                * t[w]
                * 2.2
                / (t[w] + k)
                for w in query
                if t[w]
            )
            if score > 0:
                ranked.append((score, c["chunk_id"], c))
        return sorted(ranked, reverse=True)[:5]

    return top


class ManifestIndex:
    def __init__(self):
        self._generation = None
        self._probes = {}

    def search(self, store, query, field="text"):
        from src.storage.fs_utils import check
        from src.storage.generation import pinned_generation

        check(field in ("text", "embed_text") and query.strip(), "invalid query")
        with pinned_generation(store.root) as tables:
            data = tables["chunk_manifest.jsonl"]
            if self._generation is not data:
                self._generation = data
                self._probes.clear()
            if not data:
                return []
            if field not in self._probes:
                chunks = list(map(json.loads, data.splitlines()))
                self._probes[field] = probe_field(chunks, field)
            return [{"score": s, "chunk": c} for s, _, c in self._probes[field](query)]
