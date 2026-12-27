"""Reference identities are resolved only against the pinned trial inventory."""

import re
from collections import Counter
from typing import Literal

from typing_extensions import TypedDict

from .archive import PILOT


class Candidate(TypedDict):
    source_unit_id: str
    evidence_id: str
    document: str
    section: list[str]
    locator: dict
    fact_status: str
    zone: str
    span: list[int]
    raw: str
    ref_title: str
    title_source_unit_id: str
    canonical: str
    kind: Literal[
        "fragment",
        "secondary_number",
        "standard",
        "self_identifier",
        "title_only",
        "nonstandard_document",
    ]
    status: Literal["present", "self", "missing", "excluded", "unknown"]
    reason: str
    in_corpus: bool | None


# Two mandatory region digits prevent DB61 from backtracking into DB6 + 1.
PREFIX = r"(?:DB\s*\d{2}(?:\d{2})?(?!\d)|JTG|JGJ|GB|TB|Q\s*/\s*CR)"
REF = (
    r"(?<![A-Z0-9])"
    + PREFIX
    + r"(?:\s*/\s*T)?\s*[A-Z]?\s*\d+(?:[./]\d+)*(?:\s*[-—–－|]\s*\d{4})?(?![A-Z0-9])"
)
CANDIDATE = re.compile(REF + r"|DB\s*\d{2,4}\b|(?<=/)J\s*\d+-\d{4}")
TITLE = re.compile("《([^《》]+)》")


def canonical(code):
    return re.sub("[-—–－|]", "-", re.sub(r"\s+", "", code.upper()))


def resolve(key, own, inventory):
    """An undated mention can identify a series but cannot prove a specific edition."""
    if key == own:
        return "self", "同号同版，当前文档"
    if key in inventory:
        return "present", "四份清单同号同版"
    family, sep, _ = key.partition("-")
    related = [code for code in inventory if code.partition("-")[0] == family]
    if related and (not sep or family in related):
        return "unknown", "同号但版次信息不足"
    if related:
        return "missing", "四份清单同号不同版"
    return "missing", "四份清单未收录该编号"


def candidates(e, zone, own, inventory):
    text = e.quote
    bibliography = "参考文献" in "".join("".join(e.section_path).split())
    matches = list(CANDIDATE.finditer(text))
    source = "bibliography" if bibliography else zone

    def item(m, kind, status, reason, title="", key=""):
        return {
            "source_unit_id": e.unit_id,
            "evidence_id": e.id,
            "document": e.document_sha256,
            "section": list(e.section_path),
            "locator": e.locator.model_dump(mode="json"),
            "fact_status": e.fact_status,
            "zone": source,
            "span": list(m.span()),
            "raw": m[0],
            "ref_title": title,
            "title_source_unit_id": e.unit_id if title else "",
            "canonical": key,
            "kind": kind,
            "status": status,
            "reason": reason,
            "in_corpus": {"self": True, "present": True, "missing": False}.get(status),
        }

    titles = list(TITLE.finditer(text))
    linked = set()
    for m in matches:
        if not re.fullmatch(REF, m[0]):
            if m[0].startswith("DB"):
                yield item(m, "fragment", "excluded", "仅地区标识，缺标准序号")
            else:
                yield item(m, "secondary_number", "unknown", "并列编号性质待核")
            continue
        key = canonical(m[0])
        status, reason = resolve(key, own, inventory)
        if "|" in m[0]:
            reason += "（竖线后四位数字按版年核对）"
        title = ""
        for t in titles:
            if (
                t.end() <= m.start()
                and text[t.end() : m.start()].strip() in ("", "(", "（")
            ) or (m.end() <= t.start() and not text[m.end() : t.start()].strip()):
                linked.add(t.start())
                title = t[1]
                break
        if source == "normative_refs":
            title = text[m.end() :].strip()
        if bibliography:
            title = (
                re.sub(r"^/J\s*\d+-\d{4}", "", text[m.end() :]).strip().split(".")[0]
            )
        yield item(
            m,
            "self_identifier" if status == "self" else "standard",
            status,
            reason,
            title,
            key,
        )
    for t in titles:
        if t.start() in linked:
            continue
        if t[1].endswith(("条例", "方案", "报告", "组织设计")):
            yield item(t, "nonstandard_document", "excluded", "法规或项目文件", t[1])
        else:
            yield item(t, "title_only", "unknown", "仅有题名，无编号", t[1])
    if bibliography and not matches and re.match(r"^\[\d+\]", text):
        yield item(
            re.fullmatch(r"(?s).+", text),
            "title_only",
            "unknown",
            "书目无标准编号",
            text,
        )


def inventory():
    return {canonical(d["standard"]) for d in PILOT if d.get("standard")}


def link_titles(items):
    """Fill bare body mentions only from unambiguous same-document reference entries."""
    by_key = {}
    for r in items:
        if r["zone"] == "normative_refs" and r["ref_title"] and r["kind"] == "standard":
            by_key.setdefault(r["canonical"], []).append(r)
    for r in items:
        sources = by_key.get(r["canonical"], [])
        if not r["ref_title"] and len(sources) == 1:
            r["ref_title"] = sources[0]["ref_title"]
            r["title_source_unit_id"] = sources[0]["source_unit_id"]


def citations(items):
    return [
        {
            "ref_code": r["raw"],
            "ref_title": r["ref_title"],
            "source_unit_id": r["source_unit_id"],
            "in_corpus": r["in_corpus"],
            "canonical": r["canonical"],
            "zone": r["zone"],
            "reason": r["reason"],
            "evidence_id": r["evidence_id"],
            "title_source_unit_id": r["title_source_unit_id"],
        }
        for r in items
        if r["kind"] == "standard" and r["status"] in ("present", "missing")
    ]


def summary(items, units):
    return {
        "units": units,
        "scope": "four_pinned_archives_only",
        "other_collections": "unknown",
        "inventory": sorted(inventory()),
        "occurrences": len(items),
        "by_kind": dict(Counter(r["kind"] for r in items)),
        "by_status": dict(Counter(r["status"] for r in items)),
        "missing_from_corpus": sorted(
            {r["canonical"] for r in items if r["status"] == "missing"}
        ),
    }
