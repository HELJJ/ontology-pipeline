"""Local 230 only. Return hashes, coordinates and scores, never corpus text."""

import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

import httpx
import numpy as np

from .o1_lite import PILOT, read, write
from .o3 import digest, guard_batch, require
from .o3_lite import immutable

CORPUS = "cee977a4a4fd3744c13f28763ca2e7918fa55c24d0076add79aa15c506263577"
ROOT = Path("/code/ontology-pipeline/data/legacy")
SEEDS = {x[2] for x in PILOT.values()}


def tei(data, rank=False):
    host, file, name = (
        ("127.0.0.1:18874/rerank", "/mnt/rag-stage2-rerank/tei.env", "API_KEY")
        if rank
        else ("10.13.14.230:8090/embed", "/mnt/ontology-rag/.env", "TEI_API_KEY")
    )
    with open(file) as stream:
        key = next(
            line.split("=", 1)[1].strip()
            for line in stream
            if line.startswith(name + "=")
        )
    with httpx.Client(timeout=90, trust_env=False, follow_redirects=False) as client:
        r = client.post(
            "http://" + host, headers={"Authorization": "Bearer " + key}, json=data
        )
        r.raise_for_status()
        return r.json()


def embed(texts):
    vectors = []
    for i in range(0, len(texts), 16):
        vectors.extend(tei({"inputs": texts[i : i + 16], "truncate": True}))
    a = np.asarray(vectors, dtype=np.float32)
    require(
        a.shape == (len(texts), 1024)
        and np.isfinite(a).all()
        and (np.linalg.norm(a, axis=1) > 0).all(),
        "bad embedding",
    )
    return a / np.linalg.norm(a, axis=1, keepdims=True)


def clusters(items, folder):
    if len(items) < 2:
        return []
    from sklearn.cluster import HDBSCAN

    # Pin the actual fp32 values: TEI batching can perturb pair scores on replay.
    texts = [q["question"] for q in items]
    key = digest(["bge-m3:cls", texts])
    path = folder / (key + ".questions")
    if not path.exists():
        data = embed(texts).tobytes()
        write(
            path,
            {"key": key, "digest": sha256(data).hexdigest(), "vectors": data.hex()},
        )
    immutable(path)
    record = read(path)
    data = bytes.fromhex(record["vectors"])
    require(
        record["key"] == key and sha256(data).hexdigest() == record["digest"],
        "bad vector cache",
    )
    a = np.frombuffer(data, dtype=np.float32).reshape(len(items), 1024).copy()
    labels = HDBSCAN(
        min_cluster_size=2, min_samples=1, allow_single_cluster=True
    ).fit_predict(a)
    sim = a @ a.T
    return [
        {
            "reason": "semantic_pair",
            "members": [items[i]["cq_id"], items[j]["cq_id"]],
            "score": float(sim[i, j]),
        }
        for i in range(len(items))
        for j in range(i)
        if sim[i, j] >= 0.92
        or (labels[i] >= 0 and labels[i] == labels[j] and sim[i, j] >= 0.86)
    ]


def corpus():
    docs = {}
    chunks = []
    for batch in ("night_20261221", "trial_ad209/recheck"):
        for path in sorted((ROOT / batch / "v2/m6").glob("*/semantic_units.json")):
            raw = path.read_bytes()
            d = json.loads(raw)
            key = d["document_sha256"]
            require(
                path.parent.name == key and key not in docs and path.resolve() == path,
                "corpus identity",
            )
            docs[key] = sha256(raw).hexdigest()
            for u in d["units"]:
                if u["status"] != "ready":
                    continue
                guard_batch([u.get("dataset"), u.get("split"), u.get("tags")])
                text = u["source_text"].strip()
                for i in range(0, len(text), 900):
                    chunks.append((key, u["id"], i, text[i : i + 1000]))
    require(
        digest(sorted(docs)) == CORPUS and len({r[0] for r in chunks}) == 135,
        "incomplete corpus",
    )
    return chunks, digest(docs)


def grams(text):
    s = "".join(text.lower().split())
    return [s[i : i + 2] for i in range(len(s) - 1)] or [s]


def classify(leads):
    require(leads, "empty retrieval")
    if any(x["score"] >= 0.8 and x["document"] in SEEDS for x in leads):
        return "seed_recheck"
    if any(x["score"] >= 0.8 and x["document"] not in SEEDS for x in leads):
        return "not_in_seeds"
    return "not_found_in_corpus"


class Search:
    def __init__(self, folder):
        from rank_bm25 import BM25Okapi

        self.folder = folder
        self.chunks, self.pin = corpus()
        texts = [r[-1] for r in self.chunks]
        path = folder / (digest([self.pin, "bge-m3", digest(texts)]) + ".npy")
        if not path.exists():
            a = embed(texts)
            with path.open("xb") as f:
                np.save(f, a)
            path.chmod(0o400)
        immutable(path)
        self.a = np.load(path, allow_pickle=False)
        require(
            self.a.shape == (len(texts), 1024) and np.isfinite(self.a).all(),
            "bad corpus vectors",
        )
        self.bm = BM25Okapi([grams(t) for t in texts])

    def query(self, text):
        key = digest([self.pin, "rrf100-bge-m3-rerank16-v2", text])
        path = self.folder / (key + ".hop")
        if path.exists():
            immutable(path)
            result = read(path)
            require(
                result["key"] == key
                and digest(result["value"]) == result["digest"]
                and result["value"]["corpus"] == self.pin,
                "corrupt retrieval",
            )
            return result["value"]
        result = self.retrieve(text)
        write(path, {"key": key, "value": result, "digest": digest(result)})
        return result

    def retrieve(self, text):
        scores = defaultdict(float)
        for channel in (self.bm.get_scores(grams(text)), self.a @ embed([text])[0]):
            for rank, i in enumerate(np.argsort(-channel)[:100]):
                scores[i] += 1 / (60 + rank)
        ids = sorted(scores, key=scores.get, reverse=True)[:16]
        ranked = []
        for offset in range(0, len(ids), 4):
            group = ids[offset : offset + 4]
            response = tei(
                {
                    "query": text,
                    "texts": [self.chunks[i][-1] for i in group],
                    "truncate": True,
                },
                True,
            )
            ranked.extend(
                {"index": r["index"] + offset, "score": r["score"]} for r in response
            )
        require(
            sorted(r["index"] for r in ranked) == list(range(len(ids)))
            and all(0 <= r["score"] <= 1 for r in ranked),
            "partial rerank",
        )
        leads = []
        for r in sorted(ranked, key=lambda r: -r["score"]):
            doc, uid, start, chunk = self.chunks[ids[r["index"]]]
            leads.append(
                {
                    "document": doc,
                    "unit_id": uid,
                    "start": start,
                    "sha256": digest(chunk),
                    "score": r["score"],
                }
            )
        return {
            "status": classify(leads),
            "corpus": self.pin,
            "documents": 135,
            "leads": leads,
        }
