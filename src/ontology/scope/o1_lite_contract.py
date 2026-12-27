"""Trial-only local survey of pinned parsed units. No frozen O1 input implied."""

import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from src.common.schemas import Digest

from ..support.ir.base import IRRecord, Text, fingerprint, identifier
from . import references
from .archive import PILOT

REF = references.REF

# "应" can govern a preposition ("对/用") or an adverb ("对称").
# Admit productive verb frames before excluding homographs such as 应对风险、应用范围.
YING = (
    r"(?<![对相适供感响反])应(?:当|"
    r"(?=对(?:称(?:浇筑|施工|布置|安装|设置|施作)|[^，。；<>]{1,32}?(?:进行|采取|实施|开展|加以)))"
    r"|(?=用(?!范围|领域|技术|效果|程序|情况)[^，。；<>]{1,28}?(?:填充|填塞|封堵|浇筑|修补|清理|固定|测量|检测|检查|覆盖))"
    r"|(?=力(?:求|争)|急速|变更)"
    r"|(?!用|力|急|变|对))"
)
MODAL = (
    r"必须|严禁|禁止|不得(?!不)|不应|不宜|"
    + YING
    + r"|(?<!适)(?<!因地制)宜|方可|可(?!分为|靠|能|控|少|传输性|热熔性|追溯|调式|调温|重复使用|有效提升|实现)"
)
from .usage import PROCESS, WHEN

STAGE = (
    PROCESS
    + "|"
    + r"[\u4e00-\u9fff0-9、]{0,32}?(?:行走|作业|安装|施工|浇筑|焊接|操作|拆模)时(?=[，。；]|不?应|宜|须|必须)"
)
SIGNALS = {
    "modality": MODAL,
    "stage": STAGE,
    "condition": STAGE
    + "|"
    + WHEN
    + r"|有条件的|如有[一-龥]{1,20}?(?=应|须|，)|[一-龥]{1,16}(?:堵塞|堵管)时|松开[一-龥]{1,16}时|若[^，。；<>]{1,30}?(?=，|应|宜|必须|须)|黄土隧道及[^，。]+?的隧道|[^，。；<>]{1,15}?条件下|洞口\d+\s*m范围内|掺加[^，。]+?时|因[^，。；<>]+?无法[^，。；<>]+?的|(?<![应适相])当[^，。；<>]{1,50}?时|适用于|按[^。；]{1,25}?划分",
    "exception": r"除[^。；]{1,40}?外|不适用于|下列情况除外",
}

TYPES = {
    "地方标准": "standard_local",
    "技术指南": "technical_guide",
    "工序说明": "process_doc",
    "案例汇编": "case_collection",
}


class Kind(IRRecord):
    filename: Text
    document_type: Literal[
        "standard_local", "technical_guide", "process_doc", "case_collection"
    ]
    genre: Text
    basis: Text
    confidence: float = Field(ge=0, le=1)


class Version(IRRecord):
    standard_code: str | None
    year: int | None
    currency: Literal["unknown"]
    duplicates: list[str]
    near_duplicates: list[str]
    publication_and_reference_notes: dict[str, str]
    replacement_clues: list[str]


class Section(IRRecord):
    section_id: Text
    section_path: list[Text]
    level: int
    pages: list[int]
    unit_count: int
    characters: int
    tables: int
    zones: list[Text]
    unit_ids: list[Text]


class Quality(IRRecord):
    parser: Literal["mineru", "docling"]
    m7_status: Literal["WARNING", "FAILED", "UNCHECKED", "PASS"]
    result_sha256: Digest
    gate_reasons: dict[str, list[str]]
    empty_pages: list[int]
    waiver_ref: str | None
    image: int
    equation: int
    unverified_continuations: int | None
    unresolved_boundaries: int | None


class Header(IRRecord):
    unit_id: Text
    section_path: list[str]
    caption: Text
    headers: list[str]
    notes: list[str]
    is_continued: bool
    no_th_only_td: bool
    merged_cells_complex: bool
    parent_id: str | None
    needs_review: bool


class Words(IRRecord):
    terms: list[dict[str, str]]
    aliases: list[dict[str, str]]
    tf: dict[str, int]
    header_tf: dict[str, int]
    before: int
    after: int


class LegacyReferences(IRRecord):
    """Read older trial snapshots without changing their serialized digest."""

    citations: list[dict[str, str | bool]]
    missing_from_corpus: list[str]


class References(LegacyReferences):
    corpus_scope: Literal["four_pinned_archives_only"]
    candidates: list[references.Candidate]

    @model_validator(mode="after")
    def validate_inventory(self):
        if self.citations != references.citations(
            self.candidates
        ) or self.missing_from_corpus != sorted(
            {r["canonical"] for r in self.candidates if r["status"] == "missing"}
        ):
            raise ValueError("inconsistent reference inventory")
        for r in self.candidates:
            if r["kind"] in {"standard", "self_identifier"}:
                own = next(
                    (
                        d.get("standard", "")
                        for d in PILOT
                        if d["document_id"] == r["document"]
                    ),
                    "",
                )
                status, _ = references.resolve(
                    references.canonical(r["raw"]),
                    references.canonical(own),
                    references.inventory(),
                )
                if (
                    r["status"] != status
                    or r["canonical"] != references.canonical(r["raw"])
                    or (r["kind"] == "self_identifier") != (status == "self")
                ):
                    raise ValueError("reference key or status mismatch")
            elif r["status"] not in {"excluded", "unknown"}:
                raise ValueError("unresolved reference treated as a standard")
            if r["in_corpus"] != {"self": True, "present": True, "missing": False}.get(
                r["status"]
            ):
                raise ValueError("reference membership mismatch")
        return self


DIMENSIONS = (
    "document_types",
    "versions_and_duplicates",
    "sections_and_zones",
    "table_headers",
    "terms_and_keywords",
    "parse_quality",
    "normative_references",
    "condition_exception_signals",
)


class Lite(IRRecord):
    schema_version: Literal["0.1"]
    status: Literal["trial_input_unfrozen"]
    generated_at: datetime
    corpus_digest: Digest
    document_types: dict[Digest, Kind]
    versions_and_duplicates: dict[Digest, Version]
    sections_and_zones: dict[Digest, list[Section]]
    table_headers: dict[Digest, list[Header]]
    terms_and_keywords: dict[Digest, Words]
    parse_quality: dict[Digest, Quality]
    normative_references: dict[Digest, References | LegacyReferences]
    condition_exception_signals: dict[Digest, dict[str, dict[str, list[str]]]]
    corpus_tf: dict[str, int]
    corpus_df: dict[str, int]

    @model_validator(mode="after")
    def complete(self):
        for field in DIMENSIONS:
            if set(getattr(self, field)) != {d["document_id"] for d in PILOT}:
                raise ValueError(field)
        if len({type(g) for g in self.normative_references.values()}) != 1:
            raise ValueError("mixed reference inventory schemas")
        for d in PILOT:
            k = d["document_id"]
            group = self.normative_references[k]
            if isinstance(group, References):
                units = {
                    uid
                    for section in self.sections_and_zones[k]
                    for uid in section.unit_ids
                }
                if any(
                    r["document"] != k
                    or r["source_unit_id"] not in units
                    or (
                        r["title_source_unit_id"]
                        and r["title_source_unit_id"] not in units
                    )
                    for r in group.candidates
                ):
                    raise ValueError("reference source outside document")
            q = self.parse_quality[k]
            if (
                q.result_sha256 != d["result_sha256"]
                or q.m7_status != (d["M7"] or "UNCHECKED")
                or sum(s.unit_count for s in self.sections_and_zones[k]) != d["count"]
            ):
                raise ValueError("inconsistent trial input")
        return self


def zone(e):
    title = "".join(e.section_path[0].split())
    if title == "卷首":
        return "front_matter"
    if e.parser == "docling":
        return (
            "case_record"
            if e.fact_status == "case_pending_verification"
            else "process_procedure"
        )
    if title.startswith("附录"):
        return "appendix"
    if not title[0].isdigit():
        return "front_matter"
    if "规范性引用文件" in title:
        return "normative_refs"
    if "术语和定义" in title:
        return "terms_definitions"
    if "范围" in title:
        return "scope"
    if re.search("质量检测|检验|验收|实测项目", e.section_path[-1]):
        return "inspection_acceptance"
    return "technical_requirements"


def tokens(text):
    clean = re.sub("<[^>]*>", " ", text)
    return Counter(re.findall(r"(?=([\u4e00-\u9fff]{2}))", clean))


def survey(records, stats, when):
    fields = {k: {} for k in DIMENSIONS}
    tf, df = Counter(), Counter()
    codes = references.inventory()
    for d in PILOT:
        k = d["document_id"]
        rows = [e for e in records if e.document_sha256 == k]
        fields["document_types"][k] = Kind(
            filename=d["name"],
            genre=d["genre"],
            document_type=TYPES[d["genre"]],
            basis=d.get("standard", d["name"]),
            confidence=1.0,
        )
        code = d.get("standard")
        fields["versions_and_duplicates"][k] = Version(
            standard_code=code,
            year=int(code[-4:]) if code else None,
            currency="unknown",
            duplicates=[],
            near_duplicates=[
                x["name"]
                for x in PILOT
                if x != d
                and re.sub(r"\d+", "", x["name"]) == re.sub(r"\d+", "", d["name"])
            ],
            publication_and_reference_notes={
                e.unit_id: e.quote
                for e in rows
                if zone(e) in ("front_matter", "normative_refs")
                and re.search("发布|实施|注日期", e.quote)
            },
            replacement_clues=[
                e.unit_id for e in rows if re.search("代替.*[0-9]{4}|替代标准", e.quote)
            ],
        )
        fields["parse_quality"][k] = Quality(
            parser=d["parser"].lower(),
            result_sha256=d["result_sha256"],
            m7_status=d["M7"] or "UNCHECKED",
            gate_reasons=d.get("gate", {}),
            empty_pages=d.get("empty", []),
            waiver_ref="O2 §7.1 v5" if d.get("version") == 5 else None,
            unverified_continuations=None,
            unresolved_boundaries=None,
            **stats[k],
        )
        groups = defaultdict(list)
        tables, terms, aliases, refs = [], [], [], []
        signals = {name: defaultdict(list) for name in SIGNALS}
        words, headers = Counter(), Counter()
        parents = {}
        for i, e in enumerate(rows):
            groups[e.section_path].append(e)
            text = e.quote
            if t := e.table_context:
                number = re.match(r"表\s*([A-Z0-9.]+)", t.caption)[1]
                tables.append(
                    Header(
                        unit_id=e.unit_id,
                        section_path=list(e.section_path),
                        **t.model_dump(mode="json"),
                        merged_cells_complex=bool(re.search("rowspan|colspan", text)),
                        parent_id=parents.get(number) if t.is_continued else None,
                        needs_review=t.no_th_only_td or t.is_continued,
                    )
                )
                if not t.is_continued:
                    parents[number] = e.unit_id
                headers.update(tokens(" ".join(t.headers)))
            if zone(e) == "terms_definitions" and (
                m := re.fullmatch(r"(\S+)\s+([a-zA-Z].*)", text)
            ):
                terms.append(
                    {
                        "label": m[1],
                        "english": m[2],
                        "unit_id": e.unit_id,
                        "definition": rows[i + 1].quote,
                        "definition_id": rows[i + 1].unit_id,
                    }
                )
            for m in re.finditer(
                r"([^，。；（(]+)[（(]以下简称[“「]?([^”」）)]+)", text
            ):
                aliases.append({"label": m[1], "alias": m[2], "unit_id": e.unit_id})
            refs.extend(
                references.candidates(
                    e, zone(e), references.canonical(code or ""), codes
                )
            )
            for name, pattern in SIGNALS.items():
                for signal in re.findall(pattern, text):
                    signals[name][signal].append(e.unit_id)
            if zone(e) not in ("front_matter", "normative_refs"):
                words.update(tokens(text))
        before = words.total()
        for w in (
            "进行",
            "应在",
            "采用",
            "不得",
            "可以",
            "以及",
            "要求",
            "应当",
            "应按",
        ):
            words.pop(w, None)
        tf.update(words)
        df.update(words.keys())
        fields["terms_and_keywords"][k] = Words(
            terms=terms,
            aliases=aliases,
            tf=dict(words.most_common(100)),
            header_tf=dict(headers),
            before=before,
            after=words.total(),
        )
        fields["table_headers"][k] = tables
        fields["condition_exception_signals"][k] = signals
        references.link_titles(refs)
        fields["normative_references"][k] = References(
            corpus_scope="four_pinned_archives_only",
            citations=references.citations(refs),
            candidates=refs,
            missing_from_corpus=sorted(
                {r["canonical"] for r in refs if r["status"] == "missing"}
            ),
        )
        sections = []
        for path, group in groups.items():
            pages = [e.locator.physical_page for e in group if e.parser == "mineru"]
            zones = [zone(group[0])]
            count = sum(bool(e.table_context) for e in group)
            if count:
                zones.append("parameter_table")
            sections.append(
                Section(
                    section_id=identifier("sec", k, path),
                    section_path=list(path),
                    level=len(path),
                    pages=[min(pages), max(pages)] if pages else [],
                    unit_count=len(group),
                    characters=sum(len(e.quote) for e in group),
                    tables=count,
                    zones=zones,
                    unit_ids=[e.unit_id for e in group],
                )
            )
        fields["sections_and_zones"][k] = sections
    return Lite(
        schema_version="0.1",
        status="trial_input_unfrozen",
        generated_at=when,
        corpus_digest=fingerprint([e.model_dump(mode="json") for e in records]),
        corpus_tf=dict(tf.most_common(300)),
        corpus_df={w: df[w] for w, _ in tf.most_common(300)},
        **fields,
    )
