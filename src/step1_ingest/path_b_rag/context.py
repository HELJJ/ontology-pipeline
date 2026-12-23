"""Retrieval metadata derived only from a verified M6/M7 snapshot."""

import re

from pydantic import ConfigDict

from src.common.schemas import Digest, Model

EMBED_VERSION = "titles-v1"


class UnitContext(Model):
    model_config = ConfigDict(frozen=True)
    unit_id: Digest
    document_title: str
    document_blocks: tuple[str, ...]
    section_titles: tuple[str, ...]
    # Exact predecessor prevents a filtered CQ subset from bridging another gap.
    layout_after: Digest | None = None


def _layout(unit, risks, blocks):
    if (
        unit["role"] != "metadata"
        or unit["status"] != "excluded"
        or unit["review_reasons"]
        or not unit["sources"]
        or re.search(
            r"(上接|下转|转至|续接|接上|续下)", re.sub(r"\s+", "", unit["text"])
        )
    ):
        return False
    for source in unit["sources"]:
        key = source["block"]
        block = blocks.get(key)
        if (
            not block
            or key in risks
            or block["quality_flags"]
            or source["type"] != block["type"]
        ):
            return False
        if block["type"] in {"header", "footer", "page_number"}:
            continue
        if block["type"] != "page_footnote" or not re.match(
            r"^(收稿日期|作者简介|基金项目)\s*[:：]", block["content"]
        ):
            return False
    return True


def contexts(artifact: dict, structured: dict, gate: dict) -> dict[str, UnitContext]:
    blocks = {
        f"/pages/{p}/blocks/{i}": block
        for p, page in enumerate(structured["pages"])
        for i, block in enumerate(page["blocks"])
    }
    titles = {}
    for section in structured["sections"]:
        ev = section["evidence"]
        pointer = f"/pages/{ev['page_idx']}/blocks/{ev['block_idx']}"
        titles[pointer] = section["title"].strip()
    rag = gate["purposes"]["rag"]
    scope = set(rag["scope"]) | set(rag["released"])
    risks = {
        "/".join(anchor.split("/")[:5])
        for group in gate["groups"]
        if group["risk"] != "low" or group["family"] not in {"boundary", "printed_jump"}
        for anchor in group["anchor"]
    }
    # A first-page subtitle such as a quoted accident name belongs to the
    # company heading. Never concatenate numbered sections or English aliases.
    subtitles = {}
    for key, title in titles.items():
        if key.startswith("/pages/0/") and re.match(
            r"^[“「《].*(案例|报告|通报)$", title
        ):
            prev = f"/pages/0/blocks/{int(key.split('/')[-1]) - 1}"
            if blocks.get(prev, {}).get("type") == "doc_title":
                subtitles[prev] = key

    result = {}
    previous = None
    safe = True
    last = -1
    for unit in artifact["units"]:
        safe = safe and unit["order"] == last + 1
        last = unit["order"]
        if unit["id"] not in scope:
            safe = safe and _layout(unit, risks, blocks)
            continue
        path = unit["section_path"]
        root = path[0] if path else None
        keys = ()
        if root in titles and blocks[root]["type"] == "doc_title":
            keys = (root, subtitles[root]) if root in subtitles else (root,)
        result[unit["id"]] = UnitContext(
            unit_id=unit["id"],
            document_title=" ".join(titles[k] for k in keys),
            document_blocks=keys,
            section_titles=tuple(titles.get(k, "") for k in path),
            layout_after=previous["id"]
            if safe and previous and previous["order"] + 1 < last
            else None,
        )
        previous = unit
        safe = True
    return result
