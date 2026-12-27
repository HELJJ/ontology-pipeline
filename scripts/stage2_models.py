"""230 SSH adapter. No persisted vector store or model deployment."""

import math

import numpy as np

from scripts.stage2_tei import embed, rerank


def batches(texts, limit, budget, overhead=0):
    batch = []
    size = 0
    for text in texts:
        cost = len(text) + overhead + 8
        if cost > budget:
            raise ValueError("Oversize input, no truncation")
        if batch and (len(batch) >= limit or size + cost > budget):
            yield batch
            batch = []
            size = 0
        batch.append(text)
        size += cost
    if batch:
        yield batch


def vectors(batch):
    v = np.asarray(embed(batch), dtype=float)
    if v.shape != (len(batch), 1024) or not np.isfinite(v).all():
        raise ValueError("Invalid embedding")
    norms = np.linalg.norm(v, axis=1, keepdims=True)
    if not np.all(norms > 0):
        raise ValueError("Zero embedding")
    return v / norms


class Models:
    def build(self, cs):
        matrix = np.vstack(
            [vectors(b) for b in batches([c["rich"] for c in cs], 64, 28000)]
        )
        ids = [c["chunk_id"] for c in cs]

        def dense(query):
            (vector,) = vectors([query])
            return [
                i
                for _, i in sorted(zip(matrix @ vector, ids, strict=True), reverse=True)
            ]

        return dense

    def rerank(self, query, pool, index):
        texts = [index[i]["rich"] for i in pool]
        scores = {}
        start = 0
        for batch in batches(texts, 16, 7000, len(query)):
            for row in rerank(query, batch):
                i, s = row["index"], row["score"]
                if (
                    type(i) is not int
                    or not 0 <= i < len(batch)
                    or start + i in scores
                    or type(s) not in (float, int)
                    or not math.isfinite(s)
                    or row.get("truncated")
                ):
                    raise ValueError("Invalid rerank result")
                scores[start + i] = s
            start += len(batch)
            if len(scores) != start:
                raise ValueError("Incomplete rerank result")
        return [pool[i] for i in sorted(range(len(pool)), key=lambda i: -scores[i])[:5]]
