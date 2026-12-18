"""Parser adapters for MinerU, Docling, DeepDoc, and Native Office extractors."""

from .base import ParseResult, compute_sha256
from .deepdoc import DeepDocAdapter
from .docling import DoclingAdapter
from .mineru import MinerUAdapter
from .native_docx import NativeOfficeAdapter

__all__ = [
    "DeepDocAdapter",
    "DoclingAdapter",
    "MinerUAdapter",
    "NativeOfficeAdapter",
    "ParseResult",
    "compute_sha256",
]
