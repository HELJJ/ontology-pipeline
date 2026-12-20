"""Synchronous dense TEI adapter. Callers must gate documents with load_chunks."""

import hashlib
import math
import os
import re
import sqlite3
import struct
import threading
import time
from collections.abc import Sequence
from contextlib import closing
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from urllib.parse import urlsplit

import httpx

MODEL = "BAAI/bge-m3"
BASE_URL = "http://10.13.14.230:8090/v1"
_DIM = 1024
_VECTOR = struct.Struct(f"<{_DIM}d")
_NETWORKS = tuple(
    IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def _origin(base_url: str) -> str:
    url = urlsplit(base_url)
    address = IPv4Address(url.hostname or "")
    if (
        not any(address in net for net in _NETWORKS)
        or url.scheme not in ("http", "https")
        or url.username is not None
        or url.query
        or url.fragment
        or url.path.rstrip("/") != "/v1"
        or url.port == 0
    ):
        raise ValueError("Expected private IPv4 TEI base URL ending in /v1")
    port = f":{url.port}" if url.port else ""
    return f"{url.scheme}://{address}{port}"


def _normalize(values: list) -> tuple[float, ...]:
    if (
        not isinstance(values, list)
        or len(values) != _DIM
        or any(type(x) not in (float, int) for x in values)
    ):
        raise ValueError("Expected 1024 numeric components")
    norm = math.hypot(*values)
    if not math.isfinite(norm) or not norm:
        raise ValueError("Invalid embedding norm")
    return tuple(x / norm for x in values)


def _ordered(response: dict, count: int) -> list[tuple[float, ...]]:
    rows = response.get("data")
    if not isinstance(rows, list) or len(rows) != count or response.get("truncated"):
        raise ValueError("Incomplete TEI response")
    vectors = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("truncated"):
            raise ValueError("Invalid or truncated TEI item")
        i = row.get("index")
        if type(i) is not int or not 0 <= i < count or i in vectors:
            raise ValueError("Invalid TEI index")
        vectors[i] = _normalize(row.get("embedding"))
    return [vectors[i] for i in range(count)]


def _token_counts(rows: object, size: int) -> list[int]:
    if not isinstance(rows, list) or len(rows) != size:
        raise ValueError("Incomplete TEI tokenization")
    counts = []
    for tokens in rows:
        if (
            not isinstance(tokens, list)
            or not tokens
            or any(
                not isinstance(t, dict) or type(t.get("id")) is not int for t in tokens
            )
        ):
            raise ValueError("Invalid TEI tokens")
        counts.append(len(tokens))
    return counts


class TEIEmbedder:
    dimension = _DIM

    def __init__(
        self,
        base_url: str,
        *,
        revision: str,
        cache_path: Path,
        api_key: str = "",
        local_model_id: str | None = None,
        batch_size: int = 4,
        timeout: float = 30,
        retries: int = 2,
        requests_per_second: float = 1,
    ):
        self._origin = _origin(base_url)
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
            raise ValueError("Pin a model commit or deployment manifest SHA")
        if (
            type(batch_size) is not int
            or batch_size < 1
            or type(retries) is not int
            or not 0 <= retries <= 8
        ):
            raise ValueError("Invalid batch size or retry count")
        if not all(math.isfinite(v) and v > 0 for v in (timeout, requests_per_second)):
            raise ValueError("Invalid timeout or request rate")
        self.model = f"{MODEL}@{revision}"
        self._revision = revision
        if local_model_id is not None and not local_model_id.startswith("/"):
            raise ValueError("Expected absolute TEI model mount")
        self._model_id = local_model_id or MODEL
        self._path = Path(cache_path)
        if api_key and (
            not api_key.isascii() or not api_key.isprintable() or " " in api_key
        ):
            raise ValueError("Invalid TEI bearer configuration")
        self._headers = httpx.Headers(
            {"Authorization": f"Bearer {api_key}"} if api_key else {}
        )
        self._batch = batch_size
        self._timeout = timeout
        self._retries = retries
        self._interval = 1 / requests_per_second
        self._next = 0.0
        self._lock = threading.Lock()
        self.cache_hits = self.cache_misses = self.requests = 0

    def _request(
        self, client: httpx.Client, path: str, payload: dict | None = None
    ) -> dict | list:
        for attempt in range(self._retries + 1):
            time.sleep(max(0, self._next - time.monotonic()))
            self._next = time.monotonic() + self._interval
            self.requests += 1
            delay = 0.5 * 2**attempt
            try:
                response = client.request(
                    "GET" if payload is None else "POST", path, json=payload
                )
            except (
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
            ):
                if attempt == self._retries:
                    raise
            else:
                if (
                    response.status_code not in (408, 429, 500, 502, 503, 504)
                    or attempt == self._retries
                ):
                    response.raise_for_status()
                    return response.json()
                retry_after = response.headers.get("Retry-After")
                if retry_after:
                    if not retry_after.isdecimal() or int(retry_after) > 60:
                        response.raise_for_status()
                    delay = max(delay, int(retry_after))
            self._next = max(self._next, time.monotonic() + delay)
        raise RuntimeError("No TEI attempts")

    def _client(self) -> httpx.Client:
        if "Authorization" not in self._headers:
            raise ValueError("TEI bearer required")
        return httpx.Client(
            base_url=self._origin,
            headers=self._headers,
            timeout=self._timeout,
            trust_env=False,
            follow_redirects=False,
        )

    def _info(self, client: httpx.Client) -> dict:
        info = self._request(client, "/info")
        if not isinstance(info, dict) or info.get("auto_truncate") is not False:
            raise ValueError("TEI must confirm auto_truncate=false")
        if info.get("model_id") != self._model_id:
            raise ValueError("Unexpected TEI model")
        sha = info.get("model_sha")
        if sha != self._revision and not (
            sha is None and self._model_id.startswith("/")
        ):
            raise ValueError("TEI revision missing or mismatched")
        for field in ("max_input_length", "max_client_batch_size"):
            if type(info.get(field)) is not int or info[field] <= 0:
                raise ValueError("Missing TEI limits")
        return info

    def _counts(self, client: httpx.Client, texts: list[str]) -> list[int]:
        rows = self._request(
            client, "/tokenize", {"inputs": texts, "add_special_tokens": True}
        )
        return _token_counts(rows, len(texts))

    def token_budget(self) -> int:
        """Pass as SectionChunker(max_tokens=...), alongside count_tokens."""
        with self._lock, self._client() as client:
            return min(8192, self._info(client)["max_input_length"])

    def count_tokens(self, text: str) -> int:
        """Return full length including special tokens, even when over budget."""
        return self.count_batch([text])[0]

    def count_batch(self, texts: Sequence[str]) -> list[int]:
        """Count complete inputs in order without requesting embeddings."""
        if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
            raise TypeError("Expected a sequence of strings")
        if any(not isinstance(t, str) or not t.strip() for t in texts):
            raise ValueError("Empty or invalid tokenizer input")
        if not texts:
            return []
        with self._lock, self._client() as client:
            size = min(self._batch, self._info(client)["max_client_batch_size"])
            counts = []
            for start in range(0, len(texts), size):
                counts.extend(self._counts(client, list(texts[start : start + size])))
            return counts

    def _fetch(self, pending: dict, vectors: dict, db: sqlite3.Connection) -> None:
        with self._client() as client:
            info = self._info(client)
            batch_size = min(self._batch, info["max_client_batch_size"])
            keys = list(pending)
            for start in range(0, len(keys), batch_size):
                batch = keys[start : start + batch_size]
                texts = [pending[k] for k in batch]
                counts = self._counts(client, texts)
                if max(counts) > min(8192, info["max_input_length"]):
                    raise ValueError("Whole input exceeds TEI token budget")
                result = self._request(
                    client,
                    "/v1/embeddings",
                    {
                        "model": MODEL,
                        "input": texts,
                        "encoding_format": "float",
                    },
                )
                if (
                    not isinstance(result, dict)
                    or result.get("model") != self._model_id
                ):
                    raise ValueError("Unexpected TEI response model")
                usage = result.get("usage")
                if not isinstance(usage, dict) or usage.get("prompt_tokens") != sum(
                    counts
                ):
                    raise ValueError("TEI token count mismatch or truncation")
                values = _ordered(result, len(batch))
                with db:
                    db.executemany(
                        "INSERT OR REPLACE INTO bge_dense_v2 VALUES (?, ?, ?)",
                        (
                            (self.model, k, _VECTOR.pack(*v))
                            for k, v in zip(batch, values)
                        ),
                    )
                vectors.update(zip(batch, values))

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        """Cache counters count distinct content per call. Requests include /info."""
        if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
            raise TypeError("Expected a sequence of strings")
        keys = []
        unique = {}
        for text in texts:
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Empty or invalid embedding input")
            key = hashlib.sha256(text.encode("utf-8")).digest()
            keys.append(key)
            unique[key] = text
        if not keys:
            return []
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self._path)) as db:
                db.execute("""CREATE TABLE IF NOT EXISTS bge_dense_v2 (
                    model TEXT, digest BLOB, vector BLOB, PRIMARY KEY(model, digest))""")
                vectors = {}
                pending = {}
                for key, text in unique.items():
                    row = db.execute(
                        "SELECT vector FROM bge_dense_v2 WHERE model=? AND digest=?",
                        (self.model, key),
                    ).fetchone()
                    if row is None:
                        pending[key] = text
                        continue
                    blob = row[0]
                    if not isinstance(blob, bytes) or len(blob) != _VECTOR.size:
                        raise ValueError("Invalid cached embedding size")
                    vector = _VECTOR.unpack(blob)
                    if not math.isclose(math.hypot(*vector), 1.0):
                        raise ValueError("Invalid cached embedding norm")
                    vectors[key] = vector
                self.cache_hits += len(vectors)
                self.cache_misses += len(pending)
                if pending:
                    self._fetch(pending, vectors, db)
                return [vectors[key] for key in keys]


def create_embedder(
    *, cache_path: Path | None = None, batch_size: int = 4
) -> TEIEmbedder:
    """Zero-argument R4 factory for the approved deployment only."""
    url = os.getenv("EMBEDDING_BASE_URL", BASE_URL).rstrip("/")
    if url not in (BASE_URL, BASE_URL + "/embeddings"):
        raise ValueError("Unexpected TEI endpoint")
    if os.getenv("EMBEDDING_MODEL", MODEL) != MODEL:
        raise ValueError("Expected BAAI/bge-m3")
    revision = os.environ["EMBEDDING_REVISION"]
    key = os.getenv("TEI_API_KEY")
    if not key:
        raise ValueError("TEI_API_KEY required")
    return TEIEmbedder(
        BASE_URL,
        revision=revision,
        api_key=key,
        local_model_id=os.getenv("TEI_LOCAL_MODEL_ID"),
        cache_path=cache_path
        or Path(
            os.getenv("R3_CACHE_PATH", "data/outputs/step1_index/v2/pass/bge.sqlite3")
        ),
        batch_size=batch_size,
    )
