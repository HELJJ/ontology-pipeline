"""Deterministic OOXML DOCX normalizer into M4 Document 1.0 archives."""

import hashlib
import json
import re
import shutil
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from src.step1_ingest.processing.partial_gate import fold

NS_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
UNSUPPORTED_TAGS = (
    "drawing",
    "pict",
    "object",
    "ins",
    "del",
    "commentRangeStart",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _para_text(p: ET.Element) -> str:
    return "".join(t.text or "" for t in p.findall(".//{*}t"))


def ooxml_paragraphs(docx_path: Path) -> list[str]:
    """Return 1-based OOXML paragraph texts in exact document.xml order."""
    with zipfile.ZipFile(docx_path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    return [_para_text(p) for p in root.findall(".//{*}p")]


def inspect_docx(docx_path: Path) -> dict:
    """Inspect OOXML integrity, metadata, and extract ordered logical blocks."""
    sha = _sha256(docx_path)
    core = {}
    extra_texts = {}
    unsupported = {}
    with zipfile.ZipFile(docx_path) as z:
        names = set(z.namelist())
        if "word/document.xml" not in names:
            raise ValueError(f"Missing word/document.xml in {docx_path}")
        if "docProps/core.xml" in names:
            core_root = ET.fromstring(z.read("docProps/core.xml"))
            core = {
                el.tag.split("}")[-1]: el.text.strip()
                for el in core_root
                if el.text and el.text.strip()
            }
        for entry in sorted(names):
            if re.fullmatch(
                r"word/(?:header\d*|footer\d*|footnotes|endnotes)\.xml", entry
            ):
                er = ET.fromstring(z.read(entry))
                txts = [_para_text(p).strip() for p in er.findall(".//{*}p")]
                non_empty = [t for t in txts if t]
                if non_empty:
                    extra_texts[entry] = non_empty
        root = ET.fromstring(z.read("word/document.xml"))
        for tag in UNSUPPORTED_TAGS:
            cnt = len(root.findall(f".//{{*}}{tag}"))
            if cnt:
                unsupported[tag] = cnt

    body = root.find("{*}body")
    if body is None:
        raise ValueError(f"Missing w:body in {docx_path}")

    blocks = []
    para_idx = 0
    body_p_idx = 0
    tbl_idx = 0
    for child in body:
        tag = child.tag.split("}")[-1]
        if tag == "p":
            body_p_idx += 1
            para_idx += 1
            text = _para_text(child).strip()
            if text:
                blocks.append(
                    {
                        "para_idx": para_idx,
                        "ooxml_path": f"/body/p[{body_p_idx}]",
                        "kind": "text",
                        "text": text,
                    }
                )
        elif tag == "tbl":
            tbl_idx += 1
            rows = child.findall("{*}tr")
            if len(rows) == 1 and len(rows[0].findall("{*}tc")) == 1:
                tc = rows[0].findall("{*}tc")[0]
                for cell_p_idx, p in enumerate(tc.findall("{*}p"), 1):
                    para_idx += 1
                    text = _para_text(p).strip()
                    if text:
                        blocks.append(
                            {
                                "para_idx": para_idx,
                                "ooxml_path": (
                                    f"/body/tbl[{tbl_idx}]/tr[1]/tc[1]/p[{cell_p_idx}]"
                                ),
                                "kind": "text",
                                "text": text,
                                "in_callout_box": True,
                            }
                        )
            else:
                # Multi-row or multi-column table: render HTML for fail-closed inspection.
                html_rows = []
                first_para = para_idx + 1
                for tr in rows:
                    cells = []
                    for tc in tr.findall("{*}tc"):
                        ps = tc.findall("{*}p")
                        para_idx += len(ps)
                        cell_txt = "\n".join(
                            t for p in ps if (t := _para_text(p).strip())
                        )
                        cells.append(f"<td>{cell_txt}</td>")
                    html_rows.append("<tr>" + "".join(cells) + "</tr>")
                blocks.append(
                    {
                        "para_idx": first_para,
                        "ooxml_path": f"/body/tbl[{tbl_idx}]",
                        "kind": "table",
                        "text": "<table><tbody>"
                        + "".join(html_rows)
                        + "</tbody></table>",
                    }
                )

    stem_folded = fold(docx_path.stem)
    has_l2 = False
    for i, b in enumerate(blocks):
        if b["kind"] == "table":
            b["block_type"] = "table"
            b["level"] = None
            continue
        t = b["text"]
        if (
            i == 0
            and fold(t) == stem_folded
            and not t.endswith(("。", "！", "？", "；", "：", ":"))
        ):
            b["block_type"] = "doc_title"
            b["level"] = 1
        elif re.match(r"^案例\s*\d+[：:]", t) and not t.endswith(("。", "；")):
            b["block_type"] = "paragraph_title"
            b["level"] = 2
            has_l2 = True
        elif (
            re.match(r"^[一二三四五六七八九十]+、\S", t)
            and len(t) <= 40
            and not t.endswith(("。", "；", "：", ":"))
        ):
            b["block_type"] = "paragraph_title"
            b["level"] = 3 if has_l2 else 2
        elif (
            re.match(r"^\d+\.\s+[\u4e00-\u9fff]", t)
            and len(t) <= 60
            and not t.endswith(("。", "；", "：", ":"))
            and "：" not in t
            and ":" not in t
        ):
            b["block_type"] = "paragraph_title"
            b["level"] = 2
            has_l2 = True
        else:
            b["block_type"] = "text"
            b["level"] = None

    return {
        "filename": docx_path.name,
        "sha256": sha,
        "size": docx_path.stat().st_size,
        "core": core,
        "paragraph_count": para_idx,
        "blocks": blocks,
        "extra_texts": extra_texts,
        "unsupported_elements": unsupported,
    }


def materialize_docx(docx_path: Path, out_root: Path) -> tuple[Path, dict]:
    """Create a byte-verified local M4 archive from an original OOXML DOCX file."""
    info = inspect_docx(docx_path)
    sha = info["sha256"]
    dest = out_root / sha
    raw_dir = dest / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(docx_path, dest / "original.docx")
    if _sha256(dest / "original.docx") != sha:
        raise ValueError("Copied original.docx SHA256 mismatch")

    blocks = info["blocks"]
    n = max(len(blocks), 1)
    step = 0.96 / n
    middle_blocks = []
    structured_blocks = []
    ooxml_map = []
    for idx, b in enumerate(blocks):
        y0 = round(0.02 + idx * step, 6)
        y1 = round(0.02 + (idx + 0.85) * step, 6)
        bbox = [0.05, y0, 0.95, y1]
        btype = b["block_type"]
        if btype == "table":
            m_content = [
                {
                    "type": "table_body",
                    "content": b["text"],
                    "bbox": bbox,
                    "index": b["para_idx"],
                }
            ]
        else:
            m_content = [
                {
                    "type": "text",
                    "content": b["text"],
                    "bbox": bbox,
                    "index": b["para_idx"],
                }
            ]
        m_block = {
            "type": btype,
            "bbox": bbox,
            "index": b["para_idx"],
            "content": m_content,
        }
        s_block = {
            "type": btype,
            "bbox": bbox,
            "content": b["text"],
        }
        if b["level"] is not None:
            m_block["level"] = b["level"]
            s_block["level"] = b["level"]
        middle_blocks.append(m_block)
        structured_blocks.append(s_block)
        ooxml_map.append(
            {
                "block_idx": idx,
                "para_idx": b["para_idx"],
                "ooxml_path": b["ooxml_path"],
                "in_callout_box": bool(b.get("in_callout_box")),
            }
        )

    metadata = {
        "producer": {"name": "ooxml-docx", "version": "ooxml-docx/1.0"},
        "document": {"page_count": 1, "page_count_kind": "physical"},
    }
    extensions = {
        "mineru": {"parse_mode": "ooxml_docx"},
        "docvortex_layout": {
            "pages": [{"page_idx": 0, "width_pt": 595.0, "height_pt": 842.0}]
        },
        "ooxml_docx": {
            "source_format": "docx",
            "filename": info["filename"],
            "paragraph_count": info["paragraph_count"],
            "core": info["core"],
            "unsupported_elements": info["unsupported_elements"],
            "extra_texts": info["extra_texts"],
            "blocks": ooxml_map,
        },
    }
    middle = {
        "schema": "docvortex.middle",
        "schema_version": "2.0",
        "is_full_document": True,
        "metadata": metadata,
        "extensions": extensions,
        "pages": [{"page_idx": 0, "blocks": middle_blocks}],
    }
    structured = {
        "schema": "docvortex.structured",
        "schema_version": "2.0",
        "is_full_document": True,
        "metadata": metadata,
        "extensions": extensions,
        "pages": [{"page_idx": 0, "blocks": structured_blocks}],
    }

    payloads = {
        "middle_json.json": json.dumps(middle, ensure_ascii=False).encode("utf-8"),
        "structured_content.json": json.dumps(structured, ensure_ascii=False).encode(
            "utf-8"
        ),
    }
    with zipfile.ZipFile(dest / "result.zip", "w") as zf:
        for name, data in payloads.items():
            (raw_dir / name).write_bytes(data)
            zf.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)

    record = {
        "sha256": sha,
        "file_id": sha,
        "task_id": "offline-ooxml-docx",
        "parse_status": "success",
        "preflight_level": "WARNING",
        "page_count": 1,
        "source_format": "docx",
        "filename": info["filename"],
    }
    (dest / "record.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )
    info["result_sha256"] = _sha256(dest / "result.zip")
    return dest, info
