"""R5.1 Query Preprocessor & Filter Builder.

Normalizes query text, extracts exact domain features (standard IDs, clause numbers,
and formula/symbol hints), builds unified structured filters shared across Qdrant and
BM25 branches, and validates query embeddings returned by R3 Embedder.
"""

import math
import re
import unicodedata
from collections.abc import Sequence

from pydantic import PositiveInt, model_validator

from src.common.schemas import Digest

from ..contracts import Embedder, RagChunk, Record, ReleasedUnit
from ..vector_store import _STANDARD

_DASH_RE = re.compile(r"[—–‐‑−]")
_WHITESPACE_RE = re.compile(r"\s+")
_EXPLICIT_CLAUSE_RE = re.compile(r"第\s*(\d+(?:\.\d+)*)\s*[条款节章]")
_DOTTED_CLAUSE_RE = re.compile(r"(?<![A-Za-z0-9.\-])(\d+(?:\.\d+)+)(?![A-Za-z0-9.\-])")
_MEASUREMENT_FOLLOW_RE = re.compile(
    r"^\s*(?:m/s(?:²|\^2)?|m[²³]|km|mm|cm|m(?![A-Za-z])|kg|kW|MW|MPa|kPa|Pa|kN|lx|Hz|dB|min|℃|°|%|‰)"
)
_FORMULA_HINT_RE = re.compile(
    r"\$[^$]+\$|\\[A-Za-z]+|<=|>=|°C|[≤≥<>±×÷‰%℃°²³]|"
    r"\b(?:m/s(?:\^2|²|2)?|MPa|kPa|kW|MW|kN|lx|Hz|dB)\b"
)


def _strip_control_chars(text: str) -> str:
    chars: list[str] = []
    for ch in text:
        if ch in "\t\n\r\v\f":
            chars.append(" ")
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        chars.append(ch)
    return "".join(chars)


def normalize_query_text(raw: str) -> str:
    """Clean control characters, apply NFKC compatibility normalization, and collapse spaces."""
    if not isinstance(raw, str):
        raise TypeError("Expected query string")
    cleaned = _strip_control_chars(raw)
    normalized = unicodedata.normalize("NFKC", cleaned)
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip()
    if not normalized:
        raise ValueError("Query must not be empty after normalization")
    return normalized


def _extract_standard_ids(
    text: str,
) -> tuple[tuple[str, ...], tuple[str, ...], list[tuple[int, int]]]:
    canonical_text = _DASH_RE.sub("-", text).upper()
    canonical_ids: list[str] = []
    raw_mentions: list[str] = []
    spans: list[tuple[int, int]] = []
    dated_bases: set[str] = set()

    for match in _STANDARD.finditer(canonical_text):
        prefix, number, part, year = match.groups()
        base = re.sub(r"\s+", "", prefix) + number
        if part and (year or len(part) != 4):
            base += "-" + part
        else:
            year = year or part
        spans.append(match.span())
        mention = _WHITESPACE_RE.sub(" ", match.group(0)).strip()
        if mention not in raw_mentions:
            raw_mentions.append(mention)
        if year:
            dated = f"{base}:{year}"
            dated_bases.add(base)
            if dated not in canonical_ids:
                canonical_ids.append(dated)
        elif base not in canonical_ids:
            canonical_ids.append(base)

    # Mirror R4 lexical rule: a dated standard query requires exact edition match.
    filtered_ids = tuple(cid for cid in canonical_ids if cid not in dated_bases)
    return filtered_ids, tuple(raw_mentions), spans


def _overlaps_any(start: int, end: int, spans: Sequence[tuple[int, int]]) -> bool:
    return any(start < span_end and end > span_start for span_start, span_end in spans)


def extract_query_features(normalized_text: str) -> "QueryFeatures":
    """Identify standard IDs, clause numbers, and formula/unit symbol hints."""
    standard_ids, raw_mentions, standard_spans = _extract_standard_ids(normalized_text)
    dash_text = _DASH_RE.sub("-", normalized_text)

    clauses: list[str] = []
    for match in _EXPLICIT_CLAUSE_RE.finditer(dash_text):
        clause = match.group(1)
        if clause not in clauses:
            clauses.append(clause)
    for match in _DOTTED_CLAUSE_RE.finditer(dash_text):
        start, end = match.span(1)
        if _overlaps_any(start, end, standard_spans):
            continue
        if _MEASUREMENT_FOLLOW_RE.match(dash_text[end:]):
            continue
        clause = match.group(1)
        if clause not in clauses:
            clauses.append(clause)

    formula_hints: list[str] = []
    for match in _FORMULA_HINT_RE.finditer(normalized_text):
        hint = match.group(0).strip()
        if hint and hint not in formula_hints:
            formula_hints.append(hint)

    return QueryFeatures(
        standard_ids=standard_ids,
        raw_standard_mentions=raw_mentions,
        clause_numbers=tuple(clauses),
        formula_hints=tuple(formula_hints),
    )


class QueryFeatures(Record):
    """Exact domain signals extracted from a normalized query."""

    standard_ids: tuple[str, ...] = ()
    raw_standard_mentions: tuple[str, ...] = ()
    clause_numbers: tuple[str, ...] = ()
    formula_hints: tuple[str, ...] = ()

    @property
    def has_exact_identifier(self) -> bool:
        return bool(self.standard_ids or self.clause_numbers)

    @property
    def has_formula_hint(self) -> bool:
        return bool(self.formula_hints)


class RetrievalQuery(Record):
    """Preprocessed query passed across dense encoding, BM25 recall, and RRF fusion."""

    raw: str
    normalized: str
    lexical: str
    features: QueryFeatures


def preprocess_query(raw: str) -> RetrievalQuery:
    """Normalize raw query text and extract structured domain features."""
    normalized = normalize_query_text(raw)
    lexical = _DASH_RE.sub("-", normalized)
    features = extract_query_features(normalized)
    return RetrievalQuery(
        raw=raw,
        normalized=normalized,
        lexical=lexical,
        features=features,
    )


class RetrievalFilter(Record):
    """Structured filter with identical semantics across Qdrant and BM25 branches."""

    document_sha256: Digest | None = None
    document_sha256s: tuple[Digest, ...] | None = None
    report_digest: Digest | None = None
    section: str | None = None
    section_path_prefix: tuple[str, ...] | None = None
    roles: tuple[str, ...] | None = None
    page_start: PositiveInt | None = None
    page_end: PositiveInt | None = None

    @model_validator(mode="after")
    def validate_constraints(self):
        if self.document_sha256 is not None and self.document_sha256s is not None:
            raise ValueError(
                "Specify either document_sha256 or document_sha256s, not both"
            )
        if self.document_sha256s is not None and not self.document_sha256s:
            raise ValueError("document_sha256s must be non-empty when provided")
        if self.section is not None and not self.section.strip():
            raise ValueError("section must be non-blank")
        if self.section_path_prefix is not None and (
            not self.section_path_prefix
            or any(not step.strip() for step in self.section_path_prefix)
        ):
            raise ValueError("section_path_prefix must contain non-blank segments")
        if self.roles is not None and (
            not self.roles or any(not role.strip() for role in self.roles)
        ):
            raise ValueError("roles must contain non-blank role names")
        if (
            self.page_start is not None
            and self.page_end is not None
            and self.page_start > self.page_end
        ):
            raise ValueError("page_start must be <= page_end")
        return self

    @property
    def allowed_documents(self) -> tuple[str, ...] | None:
        if self.document_sha256 is not None:
            return (self.document_sha256,)
        return self.document_sha256s

    @property
    def is_empty(self) -> bool:
        return all(
            value is None
            for value in (
                self.document_sha256,
                self.document_sha256s,
                self.report_digest,
                self.section,
                self.section_path_prefix,
                self.roles,
                self.page_start,
                self.page_end,
            )
        )

    @property
    def has_chunk_predicate(self) -> bool:
        return any(
            value is not None
            for value in (
                self.document_sha256s,
                self.section,
                self.section_path_prefix,
                self.roles,
                self.page_start,
                self.page_end,
            )
        )

    def _matches_page(self, physical_page: int) -> bool:
        if self.page_start is not None and physical_page < self.page_start:
            return False
        return not (self.page_end is not None and physical_page > self.page_end)

    def matches_unit(self, unit: ReleasedUnit) -> bool:
        """Evaluate unit-level constraints (section, section_path prefix, role, page range)."""
        if self.section is not None and unit.section != self.section:
            return False
        if self.section_path_prefix is not None:
            prefix = self.section_path_prefix
            if (
                len(unit.section_path) < len(prefix)
                or unit.section_path[: len(prefix)] != prefix
            ):
                return False
        if self.roles is not None and unit.role not in self.roles:
            return False
        return (self.page_start is None and self.page_end is None) or any(
            self._matches_page(src.physical_page) for src in unit.sources
        )

    def matches(self, chunk: RagChunk) -> bool:
        """Evaluate full document + unit constraints against a released RagChunk."""
        docs = self.allowed_documents
        if docs is not None and chunk.document_sha256 not in docs:
            return False
        if self.report_digest is not None and chunk.report_digest != self.report_digest:
            return False
        return any(self.matches_unit(unit) for unit in chunk.units)

    def to_qdrant_filter_spec(self) -> dict:
        """Return a structured filter descriptor shared between Qdrant and BM25."""
        must: list[dict] = [
            {"key": "cleaner_mode", "match": {"value": "v2"}},
            {"key": "decision", "match": {"value": "pass"}},
        ]
        if self.document_sha256 is not None:
            must.append(
                {"key": "document_sha256", "match": {"value": self.document_sha256}}
            )
        elif self.document_sha256s is not None:
            must.append(
                {
                    "key": "document_sha256",
                    "match": {"any": list(self.document_sha256s)},
                }
            )
        return {
            "qdrant_must": must,
            "report_digest": self.report_digest,
            "section": self.section,
            "section_path_prefix": list(self.section_path_prefix)
            if self.section_path_prefix is not None
            else None,
            "roles": list(self.roles) if self.roles is not None else None,
            "physical_page_range": [self.page_start, self.page_end]
            if (self.page_start is not None or self.page_end is not None)
            else None,
        }


def build_filter(
    *,
    document_sha256: str | None = None,
    document_sha256s: Sequence[str] | None = None,
    report_digest: str | None = None,
    section: str | None = None,
    section_path_prefix: str | Sequence[str] | None = None,
    role: str | None = None,
    roles: Sequence[str] | None = None,
    physical_page: int | None = None,
    page_start: int | None = None,
    page_end: int | None = None,
) -> RetrievalFilter:
    """Ergonomic factory for constructing a validated immutable RetrievalFilter."""
    normalized_docs: tuple[str, ...] | None = None
    if document_sha256s is not None:
        if isinstance(document_sha256s, (str, bytes)):
            raise TypeError("document_sha256s must be a sequence of SHA-256 digests")
        normalized_docs = tuple(dict.fromkeys(document_sha256s))

    normalized_prefix: tuple[str, ...] | None = None
    if section_path_prefix is not None:
        if isinstance(section_path_prefix, str):
            normalized_prefix = (section_path_prefix,)
        else:
            normalized_prefix = tuple(section_path_prefix)

    role_items: list[str] = []
    if role is not None:
        role_items.append(role)
    if roles is not None:
        if isinstance(roles, (str, bytes)):
            raise TypeError("roles must be a sequence of role strings")
        role_items.extend(roles)
    normalized_roles = (
        tuple(dict.fromkeys(role_items))
        if (role is not None or roles is not None)
        else None
    )

    if physical_page is not None:
        if page_start is not None or page_end is not None:
            raise ValueError("Specify physical_page or page_start/page_end, not both")
        page_start = physical_page
        page_end = physical_page

    return RetrievalFilter(
        document_sha256=document_sha256,
        document_sha256s=normalized_docs,
        report_digest=report_digest,
        section=section,
        section_path_prefix=normalized_prefix,
        roles=normalized_roles,
        page_start=page_start,
        page_end=page_end,
    )


def encode_query(
    query: RetrievalQuery | str,
    embedder: Embedder,
) -> tuple[float, ...]:
    """Encode a normalized query with R3 Embedder and validate dimension and unit norm."""
    prepared = preprocess_query(query) if isinstance(query, str) else query
    if not isinstance(prepared, RetrievalQuery):
        raise TypeError("Expected RetrievalQuery or query string")
    expected_dim = getattr(embedder, "dimension", None)
    if type(expected_dim) is not int or expected_dim <= 0:
        raise ValueError("Embedder must expose a positive integer dimension")

    vectors = embedder.embed([prepared.normalized])
    if len(vectors) != 1:
        raise ValueError(f"Expected 1 query vector from embedder, got {len(vectors)}")
    raw_vector = vectors[0]
    if len(raw_vector) != expected_dim or any(
        isinstance(v, (bool, str, bytes)) for v in raw_vector
    ):
        raise ValueError(f"Expected {expected_dim} numeric components in query vector")
    values = tuple(float(v) for v in raw_vector)
    if any(not math.isfinite(v) for v in values):
        raise ValueError("Query vector contains non-finite values")
    norm = math.hypot(*values)
    if not math.isfinite(norm) or not math.isclose(norm, 1.0, abs_tol=1e-3):
        raise ValueError(
            f"Expected unit-normalized query vector, got L2 norm={norm:.6f}"
        )
    return values
