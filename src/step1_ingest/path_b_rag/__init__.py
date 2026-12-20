"""路径B 种子文档 RAG 索引构建子包：涵盖 R1 契约、R2 分块、R3 向量编码与 R4 双路索引。"""

from .chunker import ChunkStats, SectionChunker
from .contracts import (
    Chunker,
    Embedder,
    Hit,
    Provenance,
    RagChunk,
    ReleasedUnit,
    Retriever,
    ReviewPacket,
    Source,
    Term,
    Unit,
    load_chunks,
    load_review,
)
from .contracts import HybridIndex as HybridIndexProtocol
from .embedder import BASE_URL, MODEL, TEIEmbedder, create_embedder
from .vector_store import QDRANT_230, HybridIndex, bm25

__all__ = [
    "BASE_URL",
    "MODEL",
    "QDRANT_230",
    "ChunkStats",
    "Chunker",
    "Embedder",
    "Hit",
    "HybridIndex",
    "HybridIndexProtocol",
    "Provenance",
    "RagChunk",
    "ReleasedUnit",
    "Retriever",
    "ReviewPacket",
    "SectionChunker",
    "Source",
    "TEIEmbedder",
    "Term",
    "Unit",
    "bm25",
    "create_embedder",
    "load_chunks",
    "load_review",
]
