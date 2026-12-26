"""Unit tests for M7 empty_page / blank / non-body page classification."""

import hashlib
import json
import random
from pathlib import Path
from zipfile import ZipFile

import pymupdf
import pytest

from src.step1_ingest.parsers.pdf.normalizer import normalize
from src.step1_ingest.processing.quality_checker import (
    _classify_empty_page,
    check_quality,
)
from src.step1_ingest.processing.quality_gate import check_gate
from src.step1_ingest.processing.semantic_units import project
from src.step1_ingest.processing.structure_builder import analyze
from src.step1_ingest.processing.text_cleaner import clean_with_log


def _raster_image_bytes(width: int, height: int, pixels: bytes) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csGRAY, width, height, pixels, False)
    return pix.tobytes("png")


def _make_pdf(path: Path, builder) -> bytes:
    doc = pymupdf.open()
    builder(doc)
    raw = doc.tobytes(deflate=True)
    doc.close()
    path.write_bytes(raw)
    return raw


def _make_archive(tmp_path: Path, pdf_bytes: bytes, page_blocks: list[list[dict]]) -> Path:
    doc_sha = hashlib.sha256(pdf_bytes).hexdigest()
    arch = tmp_path / doc_sha
    raw_dir = arch / "raw"
    raw_dir.mkdir(parents=True)
    (arch / "original.pdf").write_bytes(pdf_bytes)

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        sizes = [(float(p.rect.width), float(p.rect.height)) for p in pdf]

    sc_pages = []
    mid_pages = []
    layout_pages = []
    for i, ((w, h), blocks) in enumerate(zip(sizes, page_blocks, strict=True)):
        layout_pages.append({"page_idx": i, "width_pt": w, "height_pt": h})
        sc_blocks = []
        mid_blocks = []
        for idx, blk in enumerate(blocks):
            text = blk["content"]
            bbox = blk.get("bbox", [0.1, 0.2, 0.8, 0.25])
            sc_blocks.append(
                {
                    "type": blk.get("type", "text"),
                    "content": text,
                    "bbox": bbox,
                    **({"level": blk["level"]} if "level" in blk else {}),
                }
            )
            mid_blocks.append(
                {
                    "type": blk.get("type", "text"),
                    "bbox": bbox,
                    "index": idx,
                    **({"level": blk["level"]} if "level" in blk else {}),
                    "content": [
                        {
                            "type": "text",
                            "content": text,
                            "bbox": bbox,
                        }
                    ],
                }
            )
        sc_pages.append({"page_idx": i, "blocks": sc_blocks})
        mid_pages.append({"page_idx": i} if not mid_blocks else {"page_idx": i, "blocks": mid_blocks})

    metadata = {
        "producer": {"version": "mineru-test"},
        "document": {"page_count_kind": "physical", "page_count": len(sizes)},
    }
    extensions = {
        "mineru": {"parse_mode": "pdf"},
        "docvortex_layout": {"pages": layout_pages},
    }
    sc_bytes = json.dumps(
        {
            "schema": "docvortex.structured",
            "schema_version": "2.0",
            "is_full_document": True,
            "metadata": metadata,
            "extensions": extensions,
            "pages": sc_pages,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    mid_bytes = json.dumps(
        {
            "schema": "docvortex.middle",
            "schema_version": "2.0",
            "is_full_document": True,
            "metadata": metadata,
            "extensions": extensions,
            "pages": mid_pages,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    md_bytes = b""

    (raw_dir / "structured_content.json").write_bytes(sc_bytes)
    (raw_dir / "middle_json.json").write_bytes(mid_bytes)
    (raw_dir / "markdown.md").write_bytes(md_bytes)

    zip_path = arch / "result.zip"
    with ZipFile(zip_path, "w") as zf:
        zf.writestr("structured_content.json", sc_bytes)
        zf.writestr("middle_json.json", mid_bytes)
        zf.writestr("markdown.md", md_bytes)

    record = {
        "sha256": doc_sha,
        "parse_status": "success",
        "page_count": len(sizes),
        "preflight_level": "PASS",
    }
    (arch / "record.json").write_text(json.dumps(record), encoding="utf-8")
    return arch


def _run_m7(arch: Path):
    orig = normalize(arch)
    cleaned, _ = clean_with_log(orig, "v2")
    structured, review = analyze(cleaned)
    units = project(structured, review)
    units["cleaner_mode"] = "v2"
    return check_gate(structured, arch, units, "v2")


def test_blank_and_non_body_pages_allowed_without_failed(tmp_path):
    """Scanned blank, faint watermark, scan tint+noise, margin-only header/footer, notice, and solid cover."""

    def build(pdf):
        # P1: Solid colored pure cover (no text, no table)
        p1 = pdf.new_page(width=595, height=842)
        p1.draw_rect(p1.rect, color=None, fill=(0.12, 0.24, 0.45))

        # P2: Strict vector blank page
        pdf.new_page(width=595, height=842)

        # P3: Pure white scanned image (like 4970-2024 P2/P35)
        p3 = pdf.new_page(width=595, height=842)
        p3.insert_image(p3.rect, stream=_raster_image_bytes(300, 420, bytes([255]) * (300 * 420)))

        # P4: Scanned blank + faint watermark (gray ~215, like 铁路隧道防排水材料 P2/P4/P15)
        p4 = pdf.new_page(width=595, height=842)
        wm = bytearray([255] * (300 * 420))
        for y in range(150, 260):
            for x in range(60, 240):
                if (x + y) % 5 == 0:
                    wm[y * 300 + x] = 205
        p4.insert_image(p4.rect, stream=_raster_image_bytes(300, 420, bytes(wm)))

        # P5: Tinted scanned blank (paper bg ~222) + subtle scan variation + sparse dust specks
        p5 = pdf.new_page(width=595, height=842)
        rng = random.Random(42)
        tinted = bytearray(rng.randint(214, 230) for _ in range(300 * 420))
        for _ in range(18):
            rx, ry = rng.randint(20, 280), rng.randint(50, 370)
            tinted[ry * 300 + rx] = 60
        p5.insert_image(p5.rect, stream=_raster_image_bytes(300, 420, bytes(tinted)))

        # P6: Margin-only header + header rule + footer page number
        p6 = pdf.new_page(width=595, height=842)
        p6.insert_text((50, 55), "GB/T 99999-2024", fontsize=10)
        p6.draw_line((45, 72), (550, 72), width=0.8)
        p6.insert_text((290, 795), "6", fontsize=10)

        # P7: Explicit blank page notice
        p7 = pdf.new_page(width=595, height=842)
        p7.insert_text((200, 400), "Intentionally Left Blank", fontsize=12)

        # P8: Real content page with blocks extracted
        p8 = pdf.new_page(width=595, height=842)
        p8.insert_text((60, 150), "1 Scope", fontsize=14)
        p8.insert_text((60, 200), "This standard specifies tunnel waterproofing requirements.", fontsize=11)

    pdf_bytes = _make_pdf(tmp_path / "good.pdf", build)
    arch = _make_archive(
        tmp_path,
        pdf_bytes,
        [
            [],
            [],
            [],
            [],
            [],
            [],
            [],
            [
                {"type": "paragraph_title", "content": "1 Scope", "level": 1, "bbox": [0.1, 0.15, 0.4, 0.2]},
                {
                    "type": "text",
                    "content": "This standard specifies tunnel waterproofing requirements.",
                    "bbox": [0.1, 0.22, 0.85, 0.28],
                },
            ],
        ],
    )

    report = _run_m7(arch)
    assert report["source_verified"] is True
    assert report["status"] == "WARNING"
    failed_codes = [i["code"] for i in report["issues"] if i["severity"] == "FAILED"]
    assert failed_codes == []
    codes = {i["code"] for i in report["issues"]}
    assert "verified_blank_page" in codes
    assert "verified_non_body_page" in codes
    # Strict blank P2 must preserve original message
    p2_msgs = [i["message"] for i in report["issues"] if i["message"].startswith("P2 ")]
    assert p2_msgs == ["P2 原件摘要一致，空白页无绘制指令或批注"]
    # Low-risk hints must not block rag/cq
    assert report["gate"]["purposes"]["rag"]["decision"] == "pass"
    assert report["gate"]["purposes"]["cq"]["decision"] == "pass"


@pytest.mark.parametrize("kind", ["digital_text", "scanned_text", "vector_table", "scanned_table"])
def test_missed_body_or_table_page_still_fails(tmp_path, kind):
    """Pages containing real body text or tables with 0 extracted blocks MUST fail with empty_page."""

    def build(pdf):
        p1 = pdf.new_page(width=595, height=842)
        p1.insert_text((60, 150), "1 Scope", fontsize=14)
        p1.insert_text((60, 200), "Main clause content.", fontsize=11)

        p2 = pdf.new_page(width=595, height=842)
        if kind == "digital_text":
            p2.insert_text((60, 220), "Clause 4.1 Minimum thickness shall be 1.5 mm.", fontsize=11)
        elif kind == "vector_table":
            # Draw a 4x3 vector table grid in body region
            for r in range(5):
                y = 200 + r * 35
                p2.draw_line((60, y), (500, y), width=1.0)
            for c in range(4):
                x = 60 + c * 146
                p2.draw_line((x, 200), (x, 340), width=1.0)
        elif kind == "scanned_text":
            # Render real text to a raster image and embed as scanned page
            src = pymupdf.open()
            sp = src.new_page(width=595, height=842)
            sp.insert_text((60, 220), "4.1 Technical requirements for waterproof board", fontsize=12)
            sp.insert_text((60, 245), "Thickness shall not be less than 1.2 mm under test.", fontsize=11)
            sp.insert_text((60, 270), "Tensile strength shall meet Table 2 requirements.", fontsize=11)
            img = sp.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY, alpha=False).tobytes("png")
            src.close()
            p2.insert_image(p2.rect, stream=img)
        elif kind == "scanned_table":
            src = pymupdf.open()
            sp = src.new_page(width=595, height=842)
            for r in range(5):
                y = 220 + r * 30
                sp.draw_line((60, y), (500, y), width=1.2)
            for c in range(4):
                x = 60 + c * 146
                sp.draw_line((x, 220), (x, 340), width=1.2)
            sp.insert_text((70, 240), "Item", fontsize=10)
            sp.insert_text((220, 240), "Value", fontsize=10)
            img = sp.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY, alpha=False).tobytes("png")
            src.close()
            p2.insert_image(p2.rect, stream=img)

    pdf_bytes = _make_pdf(tmp_path / f"{kind}.pdf", build)
    arch = _make_archive(
        tmp_path,
        pdf_bytes,
        [
            [
                {"type": "paragraph_title", "content": "1 Scope", "level": 1, "bbox": [0.1, 0.15, 0.4, 0.2]},
                {"type": "text", "content": "Main clause content.", "bbox": [0.1, 0.22, 0.6, 0.28]},
            ],
            [],  # MinerU missed P2 completely!
        ],
    )

    doc = normalize(arch)
    qc = check_quality(doc, arch)
    assert qc["status"] == "FAILED"
    assert any(i["severity"] == "FAILED" and i["code"] == "empty_page" for i in qc["issues"])

    # Also verify direct classifier returns None
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        assert _classify_empty_page(pdf[1], 1, pdf.page_count) is None


def test_missing_original_pdf_never_relaxes_empty_page(tmp_path):
    """Without verified original.pdf bytes, even a pure blank page must remain FAILED empty_page."""

    def build(pdf):
        p1 = pdf.new_page(width=595, height=842)
        p1.insert_text((60, 150), "1 Scope", fontsize=14)
        pdf.new_page(width=595, height=842)

    pdf_bytes = _make_pdf(tmp_path / "no_orig.pdf", build)
    arch = _make_archive(
        tmp_path,
        pdf_bytes,
        [[{"type": "paragraph_title", "content": "1 Scope", "level": 1, "bbox": [0.1, 0.15, 0.4, 0.2]}], []],
    )
    (arch / "original.pdf").unlink()
    qc = check_quality(normalize(arch), arch)
    assert qc["status"] == "FAILED"
    assert any(i["severity"] == "FAILED" and i["code"] == "empty_page" for i in qc["issues"])
