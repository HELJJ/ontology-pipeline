"""Common data structures and helpers for benchmark parser adapters."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class ParseResult:
    sample_id: str
    file_name: str
    engine: str
    status: str  # success | unsupported | failed | timeout | skipped
    elapsed_seconds: float
    server_duration_seconds: float | None = None
    reused_cache: bool = False
    http_status: int | None = None
    error: str | None = None
    char_count: int = 0
    non_ws_char_count: int = 0
    table_count: int = 0
    heading_count: int = 0
    has_page_provenance: bool = False
    has_bbox_provenance: bool = False
    output_dir: str = ""
    artifacts: dict[str, str] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save_meta(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
