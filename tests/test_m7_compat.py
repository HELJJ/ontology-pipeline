"""M7 fail-closed regressions for independent source views and isolated margins."""

import json
from zipfile import ZipFile

import pymupdf
import pytest

from src.step1_ingest.parsers.pdf.normalizer import _check_text, _layout_fields
from src.step1_ingest.processing.quality_checker import _classify_empty_page
from tests.test_empty_page_rules import _make_archive, _run_m7


@pytest.mark.parametrize(
    ("item", "good", "bad"),
    [
        ({"type": "text", "content": "a_b*~`$"}, r"a\_b\*\~\`\$", r"a\_c\*\~\`\$"),
        (
            {"type": "text", "content": "2", "styles": ["superscript"]},
            "<sup>2</sup>",
            "<sub>2</sub>",
        ),
        (
            {"type": "text", "content": "2", "styles": ["subscript"]},
            "<sub>2</sub>",
            "<sub>3</sub>",
        ),
        (
            {"type": "text", "content": "A", "styles": ["bold", "underline"]},
            "<strong><u>A</u></strong>",
            "<strong><u>A</strong></u>",
        ),
        (
            {"type": "text", "content": "3", "styles": ["bold", "superscript"]},
            "<strong><sup>3</sup></strong>",
            "**3**",
        ),
        ({"type": "equation_inline", "content": "x_1"}, "$x_1$", r"$x\_1$"),
        (
            {
                "type": "hyperlink",
                "url": "a_b",
                "content": [{"type": "text", "content": "a_b"}],
            },
            r"[a\_b](a_b)",
            r"[a\_b](a_c)",
        ),
    ],
)
def test_rendering(item, good, bad):
    _check_text("test", [item], good)
    for altered in (bad, good + "1", good[:-1]):
        with pytest.raises(ValueError):
            _check_text("test", [item], altered)


def test_rotation_index():
    blocks = [
        {
            "index": 4,
            "type": "table",
            "content": [
                {"type": "table_body", "index": 4, "image_path": "images/a.webp"}
            ],
        }
    ]
    size = {"image_rotations": {"4": 270}}
    assert _layout_fields(size, blocks)["quality_flags"] == ["image_rotation:4:270"]
    for rotations in ({"0": 270}, {"4": 45}, {"4": "270"}, {"04": 270}):
        with pytest.raises(ValueError):
            _layout_fields({"image_rotations": rotations}, blocks)
    with pytest.raises(ValueError):
        _layout_fields(size, blocks * 2)


@pytest.mark.parametrize(
    ("kind", "top", "allowed"),
    [
        ("footer", 0.96, True),
        ("footer", 0.4, False),
        ("text", 0.96, False),
        ("page_footnote", 0.96, False),
        ("header", 0.96, False),
    ],
)
def test_blank_fragment(tmp_path, kind, top, allowed):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((60, 120), "body")
        arch = _make_archive(
            tmp_path,
            pdf.tobytes(),
            [
                [
                    {"type": "text", "content": "body"},
                    {"type": kind, "content": "", "bbox": [0.1, top, 0.8, top + 0.02]},
                ]
            ],
        )
    raw = arch / "raw"
    mid = raw / "middle_json.json"
    data = json.loads(mid.read_bytes())
    data["pages"][0]["blocks"][1]["content"] = []
    mid.write_text(json.dumps(data), encoding="utf8")
    with ZipFile(arch / "result.zip", "w") as out:
        for path in raw.iterdir():
            out.write(path, path.name)
    qc = _run_m7(arch)
    assert qc["source_verified"]
    codes = {i["code"] for i in qc["issues"]}
    assert ("verified_empty_margin" in codes) == allowed
    assert ("empty_fragments" in codes) != allowed
    if not allowed:
        assert qc["gate"]["purposes"]["rag"]["decision"] == "block"
        assert not qc["gate"]["purposes"]["rag"]["released"]


def test_white_background_requires_no_body():
    with pymupdf.open() as doc:
        page = doc.new_page()
        for y in range(100, 700, 50):
            page.draw_rect((100, y, 400, y + 48), color=None, fill=(1, 1, 1))
        assert _classify_empty_page(page, 0, 1)[0] == "verified_blank_page"
        page.insert_text((120, 240), "120 kg")
        assert _classify_empty_page(page, 0, 1) is None
