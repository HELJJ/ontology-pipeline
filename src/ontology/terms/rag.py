"""Build-scoped CQ retrieval. No RAG path feeds the terms handler."""

from src.ontology.builds import Builds
from src.ontology.contracts import Context, Revision
from src.step1_ingest.path_b_rag.chunker import SectionChunker
from src.step1_ingest.path_b_rag.contracts import RagChunk
from src.step1_ingest.path_b_rag.embedder import TEIEmbedder
from src.step1_ingest.path_b_rag.retriever import HybridRetriever
from src.step1_ingest.path_b_rag.vector_store import HybridIndex, bm25


class _LocalIndex:
    def __init__(self, chunks):
        self.chunks = chunks

    def search_lexical(self, query, *, limit):
        return bm25(query, self.chunks, limit=limit)


def collection(build_id: str) -> str:
    return "rag_v2_cq_" + build_id


class CQIndex:
    """Pass an isolated R3/R4 pair for hybrid mode, omit both for offline R4 BM25."""

    def __init__(
        self,
        jobs: Builds,
        context: Context,
        *,
        revision: Revision | None = None,
        embedder: TEIEmbedder | None = None,
        index: HybridIndex | None = None,
    ):
        if context.stage != "cq" or "cq" not in context.request.stages:
            raise PermissionError("requires CQ context")
        # Projection is for local lookup only. Never publish a subset to a shared index.
        if revision is not None and (
            revision not in context.request.documents or index is not None
        ):
            raise PermissionError("wrong revision or index scope")
        self._jobs = jobs
        self._ctx = context
        self._check()
        if (embedder is None) != (index is None):
            raise ValueError("need both TEI and HybridIndex")
        if index is not None and (
            index.model != embedder.model
            or not index.endpoint.endswith(
                "/collections/" + collection(context.build_id)
            )
        ):
            raise PermissionError("wrong model or index scope")
        self._mode = "hybrid" if index is not None else "bm25"
        reports = {}
        chunks = []
        chunker = None
        for rev in context.request.documents:
            if revision is not None and rev != revision:
                continue
            released = context.rag_chunks(rev.document_sha256, RagChunk)
            if not released:
                continue
            if chunker is None:
                chunker = (
                    SectionChunker()
                    if embedder is None
                    else SectionChunker(
                        count_tokens=embedder.count_tokens,
                        max_tokens=embedder.token_budget(),
                    )
                )
            self._check()
            packed = chunker.chunk(released)
            chunker.audit(released, packed)
            for chunk in packed:
                context.check_hit(chunk)
            reports[rev.document_sha256] = released[0].report_digest
            chunks.extend(packed)
            if index is not None:
                self._check()
                vectors = embedder.embed([c.embed_text for c in packed])
                self._check()
                index.upsert(packed, vectors)
        if not chunks:
            raise PermissionError("no joint RAG/CQ release")
        self.chunk_count = len(chunks)
        self._retriever = HybridRetriever(
            index=index if index is not None else _LocalIndex(tuple(chunks)),
            embedder=embedder,
            allowed_reports=reports,
        )
        self._check()

    def _check(self):
        ctx = self._ctx
        rows = self._jobs.materials(ctx.build_id)
        if (
            self._jobs.status(ctx.build_id).request != ctx.request
            or tuple(m for m in rows if "cq" in m.purposes) != ctx.materials
        ):
            raise PermissionError("CQ scope changed")

    def retrieve(self, query: str, *, limit: int = 10):
        self._check()
        hits = self._retriever.retrieve(query, limit=limit, mode=self._mode)
        for hit in hits:
            self._ctx.check_hit(hit.chunk)
        self._check()
        return hits
