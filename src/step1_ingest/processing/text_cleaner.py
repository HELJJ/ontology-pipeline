"""M5 conservative cleaning of M4 rendered prose. Never edit source evidence."""

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

from src.common.schemas import Block, Document

_INLINE = re.compile(r"\$([^$]+)\$")
_TOKEN = re.compile(r"\$[^$]+\$|[ \t\r\n\u3000]+")
_TOC = re.compile(r"目\s*录|contents|.+(?:\.{3}|…{2}|·{3})\s*\d+", re.IGNORECASE)
_NAVIGATION = re.compile(r"[（(]?\s*(?:上接|下转)\s*第\s*\d+\s*页\s*[)）]?")


def _labels(block: Block) -> list[str]:
    labels = []
    if block.type in {"header", "footer", "page_number", "page_footnote"}:
        labels.append(block.type)
    if block.type in {"text", "doc_title", "paragraph_title", "toc", "list", "footer"}:
        text = block.content.strip()
        if block.type == "toc" or _TOC.fullmatch(text):
            labels.append("toc_candidate")
        if _NAVIGATION.fullmatch(text):
            labels.append("navigation_candidate")
        if not block.formulas and (not text or re.fullmatch(r"[-_.*·…=]{3,}", text)):
            labels.append("noise_candidate")
    return labels


def _replacement(text: str, start: int, end: int) -> tuple[str, str] | None:
    gap = text[start:end]
    if not start or end == len(text):
        return "trim", ""
    if "\n" in gap or "\r" in gap:
        # Preserve paragraph/list boundaries, indentation and numbered clauses.
        if gap not in ("\n", "\r", "\r\n"):
            return None
        left, right = text[start - 1], text[end]
        if re.match(r"(?:[一二三四五六七八九十]+、|[a-z][.)）])", text[end:]):
            return None
        if re.fullmatch(r"[\u4e00-\u9fff，、][\u4e00-\u9fff]", left + right):
            return "unwrap_cjk", ""
        if re.fullmatch("[a-z][a-z]", left + right):
            return "unwrap_latin", " "
        return None
    if gap != " ":
        return "horizontal_space", " "
    return None


def _clean_block(block: Block) -> list[dict]:
    text = block.content
    if block.type != "text" or any(f.kind != "inline" for f in block.formulas):
        return []
    # If delimiters cannot be reconciled with M4, leave the whole block alone.
    if text.count("$") != 2 * len(block.formulas) or _INLINE.findall(text) != [
        f.content for f in block.formulas
    ]:
        return []
    changes = []

    def replace(match: re.Match) -> str:
        if match[0].startswith("$"):
            return match[0]
        start, end = match.span()
        result = _replacement(text, start, end)
        if result is None:
            return match[0]
        rule, after = result
        changes.append(
            {
                "rule": rule,
                "start": start,
                "end": end,
                "before": match[0],
                "after": after,
            }
        )
        return after

    block.content = _TOKEN.sub(replace, text)
    return changes


def _process(doc: Document) -> tuple[Document, dict]:
    cleaned = doc.model_copy(deep=True)
    entries = []
    for page in cleaned.pages:
        for block in page.blocks:
            original = block.content
            labels = _labels(block)
            if block.type == "page_number" and len(page.printed_candidates) > 1:
                labels.extend(["ambiguous_page_number", "noise_candidate"])
            changes = [] if labels else _clean_block(block)
            if labels or changes:
                entries.append(
                    {
                        "evidence": block.evidence.model_dump(mode="json"),
                        "original_content": original,
                        "labels": labels,
                        "changes": changes,
                    }
                )
    return cleaned, {
        "schema_version": doc.schema_version,
        "document_sha256": doc.document_sha256,
        "result_sha256": doc.result_sha256,
        "entries": entries,
    }


def clean_with_log(doc: Document, mode: str = "legacy") -> tuple[Document, dict]:
    if mode == "legacy":
        return _process(doc)
    if mode == "v2":
        from .cleaner_v2 import process_v2

        return process_v2(doc)
    raise ValueError(f"unknown cleaner mode: {mode}")


def clean_document(doc: Document, mode: str = "legacy") -> Document:
    """Return an independent Document, with only text block content cleaned."""
    return clean_with_log(doc, mode)[0]


def configured_mode(path: Path | None = None) -> str:
    if path is None:
        path = Path(__file__).resolve().parents[3] / "configs/settings.yaml"
        if not path.exists():
            return "legacy"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(config.get("cleaner", {}), dict):
        raise TypeError("invalid cleaner settings")
    return config.get("cleaner", {}).get("mode", "legacy")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--cleaner-mode", choices=("legacy", "v2"))
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    try:
        source = args.document.resolve()
        output = args.output_dir.resolve()
        paths = [output / name for name in ("cleaned.json", "cleaning_log.json")]
        if any(p.is_symlink() or (p.exists() and p.samefile(source)) for p in paths):
            raise ValueError("unsafe output path or input overwrite")
        doc = Document.model_validate_json(source.read_bytes())
        cleaned, log = clean_with_log(
            doc, args.cleaner_mode or configured_mode(args.config)
        )
        payload = cleaned.model_dump_json(indent=2)
        if Document.model_validate_json(payload) != cleaned:
            raise ValueError("Document round-trip failed")
        output.mkdir(parents=True, exist_ok=True)
        paths[1].write_text(
            json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        paths[0].write_text(payload, encoding="utf-8")
        print(doc.document_sha256, len(log["entries"]), "logged blocks", output)
    except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
        print(f"M5: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
