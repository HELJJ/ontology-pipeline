"""Synchronous dense TEI adapter. Callers must gate documents with load_chunks."""

import hashlib
import math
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


class TEIEmbedder:
    dimension = _DIM

    def __init__(
        self,
        base_url: str,
        *,
        revision: str,
        cache_path: Path,
        api_key: str = "",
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
        self._path = Path(cache_path)
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._batch = batch_size
        self._timeout = timeout
        self._retries = retries
        self._interval = 1 / requests_per_second
        self._next = 0.0
        self._lock = threading.Lock()
        self.cache_hits = self.cache_misses = self.requests = 0

    def _request(
        self, client: httpx.Client, path: str, payload: dict | None = None
    ) -> dict:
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
                    result = response.json()
                    if not isinstance(result, dict):
                        raise ValueError("Invalid TEI response")
                    return result
                retry_after = response.headers.get("Retry-After")
                if retry_after:
                    if not retry_after.isdecimal() or int(retry_after) > 60:
                        response.raise_for_status()
                    delay = max(delay, int(retry_after))
            self._next = max(self._next, time.monotonic() + delay)
        raise RuntimeError("No TEI attempts")

    def _fetch(self, pending: dict, vectors: dict, db: sqlite3.Connection) -> None:
        with httpx.Client(
            base_url=self._origin,
            headers=self._headers,
            timeout=self._timeout,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            info = self._request(client, "/info")
            if info.get("auto_truncate") is not False:
                raise ValueError("TEI must confirm auto_truncate=false")
            if info.get("model_sha") and info["model_sha"] != self._revision:
                raise ValueError("TEI revision mismatch")
            if info.get("model_id", "").split("/")[-1].lower() != "bge-m3":
                raise ValueError("Unexpected TEI model")
            keys = list(pending)
            for start in range(0, len(keys), self._batch):
                batch = keys[start : start + self._batch]
                result = self._request(
                    client,
                    "/v1/embeddings",
                    {
                        "model": MODEL,
                        "input": [pending[k] for k in batch],
                        "encoding_format": "float",
                        "truncate": False,
                    },
                )
                values = _ordered(result, len(batch))
                with db:
                    db.executemany(
                        "INSERT OR REPLACE INTO bge_dense_v1 VALUES (?, ?, ?)",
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
                db.execute("""CREATE TABLE IF NOT EXISTS bge_dense_v1 (
                    model TEXT, digest BLOB, vector BLOB, PRIMARY KEY(model, digest))""")
                vectors = {}
                pending = {}
                for key, text in unique.items():
                    row = db.execute(
                        "SELECT vector FROM bge_dense_v1 WHERE model=? AND digest=?",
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
