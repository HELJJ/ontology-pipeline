"""R4. One private Qdrant collection and one durable SQLite journal per scope."""

import ipaddress
import json
import math
import os
import re
import sqlite3
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .context import EMBED_VERSION
from .contracts import Hit, RagChunk

_NAMESPACE = uuid.UUID("d022d987-d13b-42b9-b3d4-88fa77df1711")
QDRANT_230 = "http://10.13.14.230:6333"
_STANDARD = re.compile(
    r"(?<![A-Z0-9])((?:GB|DL|NB|JB|AQ|MT|SL|HG|JG|NY|SY|DB\d{2}|YY|JT|"
    r"ISO|IEC|EN|IEEE|GBZ|GBJ|JC|CJ|SH|Q)(?:\s*/\s*(?:T|Z|IEC))?)"
    r"\s*(\d+(?:[.]\d+)*)(?:\s*-\s*(\d+))?(?:\s*:\s*(\d{4}))?(?![A-Z0-9])"
)
_WORD = re.compile(r"[\u3400-\u9fff]+|[A-Z0-9]+(?:[./-][A-Z0-9]+)*|<=|>=|[≤≥<>±%℃°]")


def _terms(text):
    text = unicodedata.normalize("NFKC", text).upper()
    text = re.sub("[—–‐‑−]", "-", text)
    exact = set()
    for match in _STANDARD.finditer(text):
        prefix, number, part, year = match.groups()
        base = re.sub(r"\s+", "", prefix) + number
        if part and (year or len(part) != 4):
            base += "-" + part
        else:
            year = year or part
        exact.add(base)
        if year:
            exact.add(base + ":" + year)
    words = []
    for word in _WORD.findall(text):
        if "\u3400" <= word[0] <= "\u9fff":
            words.extend(word)
            words.extend(word[i : i + 2] for i in range(len(word) - 1))
        else:
            words.append(word)
    return Counter(words), exact


def _rank(hits, limit):
    return sorted(hits, key=lambda h: (-h.score, h.chunk.chunk_id))[:limit]


def _check(query, limit):
    if not query.strip() or type(limit) is not int or limit <= 0:
        raise ValueError("Expected nonblank query and positive integer limit")


def bm25(query: str, chunks: Sequence[RagChunk], *, limit: int = 30) -> list[Hit]:
    """Score the authorised snapshot. Exact identifiers precede partial matches."""
    _check(query, limit)
    terms, ids = _terms(query)
    # A dated query requires the same edition for exact priority.
    ids -= {key.split(":")[0] for key in ids if ":" in key}
    docs = [(_validated(chunk), *_terms(chunk.embed_text)) for chunk in chunks]
    n = len(docs)
    df = Counter(term for _, tf, _ in docs for term in tf)
    avg = sum(tf.total() for _, tf, _ in docs) / max(n, 1) or 1
    matches, partial = [], []
    for chunk, tf, standards in docs:
        norm = 1.2 * (0.25 + 0.75 * tf.total() / avg)
        score = sum(
            math.log1p((n - df[t] + 0.5) / (df[t] + 0.5)) * tf[t] * 2.2 / (tf[t] + norm)
            for t in terms
            if t in tf
        )
        # Repeated titles should not outrank the same literal in evidence.
        if query in chunk.document_title and query not in chunk.text:
            score *= 0.25
        if chunk.low_weight:
            score *= 0.5
        if ids & standards:
            matches.append(Hit(chunk=chunk, score=score))
        elif score:
            partial.append(Hit(chunk=chunk, score=score))
    bonus = max((hit.score for hit in partial), default=0) + 1
    return _rank(
        partial + [Hit(chunk=h.chunk, score=h.score + bonus) for h in matches], limit
    )


def _vector(values):
    if len(values) != 1024 or any(isinstance(v, (bool, str, bytes)) for v in values):
        raise ValueError("Expected 1024 numeric components")
    values = list(map(float, values))
    if not math.isclose(math.hypot(*values), 1, abs_tol=1e-3):
        raise ValueError("Expected finite unit vector")
    return values


def _point(key):
    return str(uuid.uuid5(_NAMESPACE, key))


def _validated(chunk):
    if not isinstance(chunk, RagChunk):
        raise TypeError("Expected released RagChunk")
    chunk = RagChunk.model_validate_json(chunk.model_dump_json())
    if chunk.cleaner_mode != "v2":
        raise PermissionError("Only V2 releases allowed")
    return chunk


class HybridIndex:
    """Synchronous small-corpus implementation. Single writer per database."""

    @classmethod
    def on_230(cls, path: Path, *, collection: str, model: str):
        """Bind the deployment credential only to its approved origin."""
        key = os.environ.get("QDRANT_API_KEY")
        if not key or not key.isascii() or not key.isprintable() or key.strip() != key:
            raise ValueError("Missing or invalid QDRANT_API_KEY")
        return cls(
            path, url=QDRANT_230, collection=collection, model=model, api_key=key
        )

    def __init__(
        self,
        path: Path,
        *,
        url: str,
        collection: str,
        model: str,
        api_key: str | None = None,
    ):
        parts = urlsplit(url)
        addr = ipaddress.ip_address(parts.hostname or "")
        if (
            parts.scheme not in ("http", "https")
            or parts.username is not None
            or parts.path.rstrip("/")
            or parts.query
            or parts.fragment
            or not any(
                addr in ipaddress.ip_network(net)
                for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
            )
        ):
            raise ValueError("Expected private Qdrant origin")
        if (
            not re.fullmatch(r"rag_(?:v2|r5_test)_[a-zA-Z0-9_-]+", collection)
            or not model.strip()
        ):
            raise ValueError(
                "Dedicated rag_v2_* or rag_r5_test_* collection and fixed model required"
            )
        self.path = Path(path)
        self.endpoint = url.rstrip("/") + "/collections/" + collection
        self.model = model
        self._binding_model = f"{model}:{EMBED_VERSION}"
        self._headers = {"api-key": api_key} if api_key else {}
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS binding (id INTEGER PRIMARY KEY, endpoint, model)"
            )
            db.execute(
                "INSERT OR IGNORE INTO binding VALUES (1,?,?)",
                (self.endpoint, self._binding_model),
            )
            self._binding(db)
            db.execute(
                "CREATE TABLE IF NOT EXISTS chunks (id TEXT PRIMARY KEY, doc, body, vec)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS dirty (doc TEXT PRIMARY KEY)")

    def _binding(self, db):
        if db.execute("SELECT endpoint,model FROM binding WHERE id=1").fetchone() != (
            self.endpoint,
            self._binding_model,
        ):
            raise ValueError("Index binding mismatch")

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=60)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _request(self, method, route="", body=None):
        with httpx.Client(
            trust_env=False, follow_redirects=False, headers=self._headers, timeout=30
        ) as client:
            response = client.request(method, self.endpoint + route, json=body)
            response.raise_for_status()
            result = response.json()
            if result["status"] != "ok":
                raise RuntimeError("Qdrant request failed")
            return result["result"]

    def _ensure(self, db):
        try:
            info = self._request("GET")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            # Persist the full replay intent before the first remote change.
            db.execute("INSERT OR IGNORE INTO dirty SELECT DISTINCT doc FROM chunks")
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            if (
                self._request(
                    "PUT", body={"vectors": {"size": 1024, "distance": "Cosine"}}
                )
                is not True
            ):
                raise RuntimeError("Collection creation failed")
            info = self._request("GET")
        params = info["config"]["params"]["vectors"]
        if params["size"] != 1024 or params["distance"] != "Cosine":
            raise ValueError("Wrong Qdrant collection schema")

    def _payload(self, doc):
        return {
            "document_sha256": doc,
            "cleaner_mode": "v2",
            "decision": "pass",
            "model": self.model,
            "embed_version": EMBED_VERSION,
        }

    def _sync(self, db):
        self._binding(db)
        self._ensure(db)
        for (doc,) in db.execute("SELECT doc FROM dirty").fetchall():
            payload = self._payload(doc)
            conditions = [{"key": k, "match": {"value": v}} for k, v in payload.items()]
            result = self._request(
                "POST", "/points/delete?wait=true", {"filter": {"must": conditions}}
            )
            if result["status"] != "completed":
                raise RuntimeError("Deletion incomplete")
            rows = db.execute("SELECT id,vec FROM chunks WHERE doc=?", (doc,))
            while batch := rows.fetchmany(64):
                points = [
                    {
                        "id": _point(key),
                        "payload": dict(payload, chunk_id=key),
                        "vector": _vector(json.loads(vec)),
                    }
                    for key, vec in batch
                ]
                if (
                    self._request("PUT", "/points?wait=true", {"points": points})[
                        "status"
                    ]
                    != "completed"
                ):
                    raise RuntimeError("Upsert incomplete")
            db.execute("DELETE FROM dirty WHERE doc=?", (doc,))

    def recover(self, *, rebuild=False):
        with self._transaction() as db:
            if rebuild:
                self._binding(db)
                db.execute(
                    "INSERT OR IGNORE INTO dirty SELECT DISTINCT doc FROM chunks"
                )
                db.commit()
                db.execute("BEGIN IMMEDIATE")
            self._sync(db)

    def upsert(
        self, chunks: Sequence[RagChunk], vectors: Sequence[Sequence[float]]
    ) -> None:
        if not chunks or len(chunks) != len(vectors):
            raise ValueError("One complete document and aligned vectors required")
        rows = {}
        snapshot = None
        for raw, vector in zip(chunks, vectors, strict=True):
            chunk = _validated(raw)
            meta = chunk.model_dump(exclude={"units", "contexts"})
            if snapshot is not None and snapshot != meta:
                raise ValueError("Mixed document snapshots")
            snapshot = meta
            row = (chunk.model_dump_json(), json.dumps(_vector(vector)))
            if rows.setdefault(chunk.chunk_id, row) != row:
                raise ValueError("Conflicting duplicate")
        self._replace(chunk.document_sha256, rows)

    def delete(self, document_sha256: str) -> None:
        if not re.fullmatch("[0-9a-f]{64}", document_sha256):
            raise ValueError("Expected document SHA-256")
        self._replace(document_sha256, {})

    def _replace(self, doc, rows):
        with self._transaction() as db:
            self._binding(db)
            previous = {
                k: (b, v)
                for k, b, v in db.execute(
                    "SELECT id,body,vec FROM chunks WHERE doc=?", (doc,)
                )
            }
            if previous != rows:
                db.execute("DELETE FROM chunks WHERE doc=?", (doc,))
                db.executemany(
                    "INSERT INTO chunks VALUES (?,?,?,?)",
                    [(key, doc, *row) for key, row in rows.items()],
                )
                db.execute("INSERT OR IGNORE INTO dirty VALUES (?)", (doc,))
        self.recover()

    def _load_allowed(
        self,
        db,
        *,
        document_sha256: str | None = None,
        report_digest: str | None = None,
        predicate: Callable[[RagChunk], bool] | None = None,
    ) -> dict[str, RagChunk]:
        allowed = {}
        for key, doc, body in db.execute("SELECT id,doc,body FROM chunks"):
            if document_sha256 is not None and doc != document_sha256:
                continue
            chunk = _validated(RagChunk.model_validate_json(body))
            if chunk.chunk_id != key or doc != chunk.document_sha256:
                raise ValueError("Corrupt chunk mapping")
            if report_digest is not None and report_digest != chunk.report_digest:
                continue
            if predicate is not None and not predicate(chunk):
                continue
            allowed[_point(key)] = chunk
        return allowed

    def search_lexical(
        self,
        query: str,
        *,
        limit: int = 30,
        document_sha256: str | None = None,
        report_digest: str | None = None,
        predicate: Callable[[RagChunk], bool] | None = None,
    ) -> list[Hit]:
        """Return lexical BM25 hits from the synchronized authorized snapshot."""
        _check(query, limit)
        with self._transaction() as db:
            self._sync(db)
            allowed = self._load_allowed(
                db,
                document_sha256=document_sha256,
                report_digest=report_digest,
                predicate=predicate,
            )
            if not allowed:
                return []
            return bm25(query, list(allowed.values()), limit=limit)

    def search_branches(
        self,
        query: str,
        vector: Sequence[float],
        *,
        limit: int = 30,
        document_sha256: str | None = None,
        report_digest: str | None = None,
        predicate: Callable[[RagChunk], bool] | None = None,
    ):
        """Return (dense, lexical) from the same snapshot for external RRF."""
        _check(query, limit)
        vector = _vector(vector)
        with self._transaction() as db:
            self._sync(db)
            allowed = self._load_allowed(
                db,
                document_sha256=document_sha256,
                report_digest=report_digest,
                predicate=predicate,
            )
            if not allowed:
                return [], []
            result = self._request(
                "POST",
                "/points/query",
                {
                    "query": vector,
                    "filter": {"must": [{"has_id": list(allowed)}]},
                    "params": {"exact": True},
                    "limit": len(allowed),
                    "with_payload": True,
                },
            )
            dense = []
            for point in result["points"]:
                chunk = allowed.pop(point["id"])
                expected = dict(
                    self._payload(chunk.document_sha256), chunk_id=chunk.chunk_id
                )
                if point["payload"] != expected:
                    raise ValueError("Unexpected point metadata")
                dense.append(Hit(chunk=chunk, score=point["score"]))
            if allowed:
                raise RuntimeError(
                    "Incomplete Qdrant snapshot, recover(rebuild=True) required"
                )
            return _rank(dense, limit), bm25(
                query, [h.chunk for h in dense], limit=limit
            )

    def search(
        self,
        query: str,
        vector: Sequence[float],
        *,
        limit: int,
        document_sha256: str | None = None,
        report_digest: str | None = None,
        predicate: Callable[[RagChunk], bool] | None = None,
    ) -> list[Hit]:
        _check(query, limit)
        branches = self.search_branches(
            query,
            vector,
            limit=max(30, limit),
            document_sha256=document_sha256,
            report_digest=report_digest,
            predicate=predicate,
        )
        scores = Counter()
        chunks = {}
        for branch in branches:
            for rank, hit in enumerate(branch, 1):
                key = hit.chunk.chunk_id
                scores[key] += 1 / (60 + rank)
                chunks[key] = hit.chunk
        ids = _terms(query)[1]
        ids -= {key.split(":")[0] for key in ids if ":" in key}
        if ids:
            for key, chunk in chunks.items():
                if ids & _terms(chunk.embed_text)[1]:
                    scores[key] += 2 / 61
        return _rank([Hit(chunk=chunks[k], score=v) for k, v in scores.items()], limit)
