"""Normalize one locally materialized MinerU result without merging blocks."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

from src.common.schemas import (
    Block,
    Continuation,
    Document,
    Evidence,
    Formula,
    Fragment,
    Page,
    PrintedCandidate,
    Section,
)


def _equal(path, observed, expected):
    if observed != expected:
        raise ValueError(f"{path}: {str(observed)[:120]!r} != {str(expected)[:120]!r}")


def _verified_read(root: Path, archive: ZipFile, name: str) -> bytes:
    if archive.namelist().count(name) != 1:
        raise ValueError(f"missing or ambiguous ZIP entry: {name}")
    data = (root / name).read_bytes()
    packaged = archive.read(name)
    if data != packaged:
        offset = next(
            (i for i, (a, b) in enumerate(zip(data, packaged)) if a != b),
            min(len(data), len(packaged)),
        )
        raise ValueError(f"raw/{name} differs from result.zip at byte {offset}")
    return data


def _fragments(items, parent: Evidence, formulas: list[Formula]):
    result = []
    for n, item in enumerate(items):
        ev = Evidence(
            document_sha256=parent.document_sha256,
            result_sha256=parent.result_sha256,
            page_idx=parent.page_idx,
            block_idx=parent.block_idx,
            subpath=f"{parent.subpath}/content/{n}",
            index=item.get("index"),
            bbox=item.get("bbox"),
        )
        kind, value = item["type"], item["content"]
        fragment = Fragment(
            type=kind,
            evidence=ev,
            styles=item.get("styles", []),
            image_path=item.get("image_path"),
        )
        if isinstance(value, list):
            fragment.children = _fragments(value, ev, formulas)
        elif isinstance(value, str):
            fragment.content = value
            if kind in {"equation_inline", "equation", "equation_display"}:
                formulas.append(
                    Formula(
                        kind="inline" if kind == "equation_inline" else "display",
                        content=value,
                        evidence=ev,
                    )
                )
            if kind == "table_body":
                for match in re.finditer(r"<eq>(.*?)</eq>", value, re.DOTALL):
                    formulas.append(
                        Formula(
                            kind="table",
                            content=match[1],
                            evidence=ev,
                            span=match.span(1),
                        )
                    )
        else:
            raise TypeError(f"unexpected content at {ev.subpath}")
        result.append(fragment)
    return result


_STYLE_TAGS = {
    (): ("", ""),
    ("bold",): ("**", "**"),
    ("underline",): ("<u>", "</u>"),
    ("superscript",): ("<sup>", "</sup>"),
    ("subscript",): ("<sub>", "</sub>"),
    ("bold", "superscript"): ("<strong><sup>", "</sup></strong>"),
    ("bold", "underline"): ("<strong><u>", "</u></strong>"),
}


def _check_text(path, items, rendered):
    """Consume literal source characters and only their declared rendering syntax."""
    pos = 0

    def consume(token):
        nonlocal pos
        if not rendered.startswith(token, pos):
            raise ValueError(
                f"{path} at {pos}: expected {token[:60]!r}, got {rendered[pos : pos + 60]!r}"
            )
        pos += len(token)

    def match(item, label=False):
        kind, value = item["type"], item["content"]
        left, right = _STYLE_TAGS[tuple(item.get("styles", []))]
        consume(left)
        if kind == "hyperlink":
            consume("[")
            for child in value:
                match(child, label=True)
            url = item["url"].replace("(", "%28").replace(")", "%29")
            consume(f"]({url})")
        elif kind == "equation_inline":
            consume(f"${value}$")
        elif kind == "text":
            for char in value:
                if (
                    char in "~*_`$"
                    or (label and char in "[]")
                    or (pos == 0 and value.startswith("- "))
                ) and rendered.startswith("\\" + char, pos):
                    consume("\\")
                consume(char)
        else:
            raise ValueError(f"unsupported text fragment: {kind}")
        consume(right)

    for item in items:
        match(item.model_dump() if isinstance(item, Fragment) else item)
    _equal(path + " trailing text", rendered[pos:], "")


def _layout_fields(size, blocks):
    """Rotation keys refer to raw indices (not positions in the block list)."""
    fields = size.copy()
    rotations = fields.pop("image_rotations", {})
    if not isinstance(rotations, dict):
        raise TypeError("invalid image_rotations")
    for key, angle in rotations.items():
        matches = [b for b in blocks if str(b.get("index")) == key]
        if (
            len(matches) != 1
            or type(matches[0]["index"]) is not int
            or matches[0]["index"] < 0
            or type(angle) is not int
            or angle not in (90, 180, 270)
        ):
            raise ValueError(f"invalid rotation {key}: {angle}")
        block = matches[0]
        kind = block["type"]
        if kind not in {"image", "table", "chart"}:
            raise ValueError("rotation on non-image block")
        bodies = [f for f in block["content"] if f["type"] == kind + "_body"]
        if (
            len(bodies) != 1
            or type(bodies[0].get("index")) is not int
            or bodies[0].get("index") != block["index"]
            or not bodies[0].get("image_path")
        ):
            raise ValueError("rotation missing matching crop")
    if rotations:
        if "quality_flags" in fields:
            raise ValueError("unexpected layout flags")
        fields["quality_flags"] = [
            f"image_rotation:{key}:{angle}" for key, angle in rotations.items()
        ]
    return fields


def _block(m, s, ev: Evidence, root, archive):
    for key in ("type", "bbox", "level", "continues_prev", "sub_type"):
        _equal(key, m.get(key), s.get(key))
    formulas = []
    display = m["type"] == "equation" and isinstance(m["content"], str)
    if display:
        _equal("display formula", m["content"], s["content"])
        _equal("formula crop", m["image_path"], s["image_source"])
        name = m["image_path"]
        if not re.fullmatch(r"images/[A-Za-z0-9_-]+\.webp", name):
            raise ValueError("invalid equation crop path")
        _verified_read(root, archive, name)
        formulas.append(Formula(kind="display", content=m["content"], evidence=ev))
        fragments = []
    else:
        fragments = _fragments(m["content"], ev, formulas)
    block = Block(
        evidence=ev,
        fragments=fragments,
        formulas=formulas,
        **{k: v for k, v in s.items() if k not in {"bbox", "sub_type"}},
    )
    if "sub_type" in s:
        block.quality_flags.append("sub_type:" + s["sub_type"])
    if display:
        return block
    if block.type in {"table", "image", "chart"}:
        bodies = [f for f in fragments if f.type == block.type + "_body"]
        _equal("body count", len(bodies), 1)
        name = bodies[0].image_path
        _equal("image_source", name, block.image_source)
        if name is not None:
            if not re.fullmatch(r"images/[A-Za-z0-9_-]+\.[A-Za-z0-9]+", name):
                raise ValueError(f"invalid image path {name!r}")
            _verified_read(root, archive, name)
        else:
            block.quality_flags.append("missing_crop")
        for role, annotations in (
            ("caption", block.captions),
            ("footnote", block.footnotes),
        ):
            parts = [f for f in m["content"] if f["type"] == f"{block.type}_{role}"]
            _equal(role + " count", len(parts), len(annotations))
            for part, annotation in zip(parts, annotations):
                _equal(role + " bbox", part["bbox"], list(annotation.bbox))
                _check_text(role, part["content"], annotation.content)
    elif block.type == "code" and m.get("sub_type") == "algorithm":
        _equal("algorithm body", [f.type for f in fragments], ["algorithm_body"])
        _check_text("algorithm", m["content"][0]["content"], block.content)
    elif block.type == "index":
        lines = []
        for item in m["content"]:
            if (
                item["type"] != "text"
                or item.get("styles")
                or any(
                    part["type"] != "text" or part.get("styles")
                    for part in item["content"]
                )
            ):
                raise ValueError("unsupported index style")
            line = "".join(part["content"] for part in item["content"]).rstrip(" ")
            lines.append("- " + line.lstrip(" "))
        _equal("index", "\n".join(lines), block.content)
    else:
        _check_text("content", m["content"], block.content)
    return block


def _relations(pages: list[Page]) -> list[Continuation]:
    links = []
    previous = None
    margins = {"header", "footer", "page_number", "page_footnote"}
    for page in pages:
        markers = [
            b.evidence
            for b in page.blocks
            if re.search(r"上接\s*第\s*\d+\s*页", b.content)
        ]
        for b in page.blocks:
            if b.continues_prev:
                candidate = previous if previous and previous.type == b.type else None
                conflict = any(e.block_idx > b.evidence.block_idx for e in markers)
                links.append(
                    Continuation(
                        previous=candidate.evidence if candidate else None,
                        current=b.evidence,
                        markers=markers,
                        status="conflict" if conflict else "unverified",
                    )
                )
                b.quality_flags.append(
                    "continuation_conflict" if conflict else "continuation_unverified"
                )
                if conflict:
                    page.quality_flags.append("possible_mixed_articles")
            if b.type not in margins:
                previous = b
    return links


def _pages(middle, structured, record, digest, root, archive):
    _equal(
        "middle schema",
        (middle["schema"], middle["schema_version"]),
        ("docvortex.middle", "2.0"),
    )
    for field in ("metadata", "extensions"):
        _equal(field, middle[field], structured[field])
    count = record["page_count"]
    metadata = middle["metadata"]["document"]
    _equal("page_count_kind", metadata["page_count_kind"], "physical")
    _equal("page_count", metadata["page_count"], count)
    layout = middle["extensions"]["docvortex_layout"]["pages"]
    _equal("layout length", len(layout), count)
    for view in (middle, structured):
        _equal("is_full_document", view["is_full_document"], True)
        _equal("pages length", len(view["pages"]), count)
    pages = []
    for i, (mp, sp, size) in enumerate(
        zip(middle["pages"], structured["pages"], layout)
    ):
        path = f"pages/{i}"
        for source in (mp, sp, size):
            _equal(f"{path}/page_idx", source["page_idx"], i)
        size = _layout_fields(size, mp.get("blocks", []))
        if set(mp) == {"page_idx"} and sp["blocks"] == []:
            # Keep the physical page. M7 still blocks an empty page.
            pages.append(Page(physical_page=i + 1, blocks=[], **size))
            continue
        _equal(f"{path}/blocks length", len(mp["blocks"]), len(sp["blocks"]))
        page = Page(physical_page=i + 1, blocks=[], **size)
        for j, (m, s) in enumerate(zip(mp["blocks"], sp["blocks"])):
            try:
                ev = Evidence(
                    document_sha256=record["sha256"],
                    result_sha256=digest,
                    page_idx=i,
                    block_idx=j,
                    index=m.get("index"),
                    bbox=m["bbox"],
                )
                b = _block(m, s, ev, root, archive)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                raise ValueError(f"{path}/blocks/{j}: {exc}") from exc
            if b.type == "page_number":
                page.printed_candidates.append(
                    PrintedCandidate(text=b.content, evidence=ev)
                )
            page.blocks.append(b)
        if len(page.printed_candidates) > 1:
            page.quality_flags.append("multiple_printed_candidates")
        pages.append(page)
    return pages


def normalize(doc_dir: Path) -> Document:
    """Read a shared doc_dir, verify raw inputs against ZIP and return M4 v1."""
    record = json.loads((doc_dir / "record.json").read_bytes())
    _equal("document SHA256", doc_dir.name, record["sha256"])
    _equal("parse_status", record["parse_status"], "success")
    root = doc_dir / "raw"
    with (doc_dir / "result.zip").open("rb") as stream:
        sha = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
        digest = sha.hexdigest()
        with ZipFile(stream) as archive:
            middle = json.loads(_verified_read(root, archive, "middle_json.json"))
            structured = json.loads(
                _verified_read(root, archive, "structured_content.json")
            )
            pages = _pages(middle, structured, record, digest, root, archive)
    sections = [
        Section(title=b.content, level=b.level, evidence=b.evidence)
        for p in pages
        for b in p.blocks
        if b.type in {"doc_title", "paragraph_title"}
    ]
    return Document(
        schema_version="1.0",
        document_sha256=doc_dir.name,
        result_sha256=digest,
        page_count=len(pages),
        producer_version=middle["metadata"]["producer"]["version"],
        parse_mode=middle["extensions"]["mineru"]["parse_mode"],
        preflight_level=record["preflight_level"],
        pages=pages,
        sections=sections,
        continuations=_relations(pages),
        quality_flags=["preflight_warning"]
        if record["preflight_level"] == "WARNING"
        else [],
    )


def write_document(doc_dir: Path) -> Path:
    doc = normalize(doc_dir)
    output = doc_dir / "normalized" / "document.json"
    output.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(doc.model_dump_json(indent=2), encoding="utf-8")
        if Document.model_validate_json(tmp.read_bytes()) != doc:
            raise ValueError("normalized JSON round trip failed")
        tmp.replace(output)
    finally:
        tmp.unlink(missing_ok=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("doc_dir", type=Path)
    args = parser.parse_args()
    try:
        print(write_document(args.doc_dir))
    except (OSError, ValueError, KeyError, TypeError, BadZipFile) as exc:
        parser.exit(1, f"{args.doc_dir}: {exc}\n")


if __name__ == "__main__":
    main()
