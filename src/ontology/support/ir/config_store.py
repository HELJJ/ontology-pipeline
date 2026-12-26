import json
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import Field, NonNegativeInt, PositiveInt, model_validator

from src.common.schemas import Digest

from .base import IRRecord, Refs, Text, fingerprint, norm


def atomic(path, blob):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as f:
        tmp = Path(f.name)
        try:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode()


Version = Annotated[str, Field(pattern=r"^v[0-9]+(\.[0-9]+)+$")]


class Config(IRRecord):
    schema_version: Literal["1.0"] = "1.0"
    version: Version
    review_status: Literal["draft", "approved", "edited"]

    @property
    def config_digest(self):
        return fingerprint(self.model_dump(mode="json"))


class FactPolicy(IRRecord):
    standard_clause_status: Literal["normative_source"]
    process_doc_status: Literal["process_source"]
    case_doc_status: Literal["case_pending_verification"]
    unknown_currency_action: Literal["mark_unknown_no_assumption"]


class Domain(IRRecord):
    theme: Text
    application: Text
    granularity: Text
    in_scope: Refs
    out_of_scope: Refs
    fact_policy: FactPolicy


class SectionPolicy(IRRecord):
    excluded_zones: Refs
    guaranteed_zones: Refs
    exclude_title_patterns: tuple[str, ...]

    @model_validator(mode="after")
    def check(self):
        if (
            not {"front_matter", "normative_refs"} <= set(self.excluded_zones)
            or not {"terms_definitions", "parameter_table", "inspection_acceptance"}
            <= set(self.guaranteed_zones)
            or set(self.excluded_zones) & set(self.guaranteed_zones)
        ):
            raise ValueError("invalid zone policy")
        for pattern in self.exclude_title_patterns:
            re.compile(pattern)
        return self


class Document(IRRecord):
    document_sha256: Digest
    filename: Text


class Included(Document):
    result_sha256: Digest
    document_type: Literal[
        "standard_gb",
        "standard_industry",
        "standard_local",
        "standard_enterprise",
        "technical_guide",
        "process_doc",
        "case_collection",
        "paper",
        "patent",
        "other",
    ]
    standard_code: Text | None = None
    currency: Literal["active", "superseded", "unknown"]
    parser: Literal["mineru", "docling"]
    m7_status: Literal["PASS", "WARNING", "FAILED", "UNCHECKED"]
    release_eligibility: Literal["formal_eligible", "trial_only"]
    quality_risk_note: Text | None = None

    @model_validator(mode="after")
    def check(self):
        if (
            self.m7_status in ("FAILED", "UNCHECKED")
            and self.release_eligibility != "trial_only"
        ):
            raise ValueError("trial_only required")
        return self


class Drafting(Included):
    selection_reason: Text


class Holdout(Included):
    holdout_purpose: Text


class Excluded(Document):
    exclude_reason: Literal["duplicate", "superseded", "out_of_scope", "parse_broken"]
    detail: Text


class Documents(IRRecord):
    drafting: Annotated[tuple[Drafting, ...], Field(min_length=1)]
    holdout: tuple[Holdout, ...]
    excluded: tuple[Excluded, ...]

    @model_validator(mode="after")
    def check(self):
        ids = [d.document_sha256 for d in self.drafting + self.holdout + self.excluded]
        if len(ids) != len(set(ids)):
            raise ValueError("overlapping document sets")
        return self


class Scope(Config):
    config_kind: Literal["scope"] = "scope"
    project_slug: Text
    o1_lite_digest: Digest
    created_at: datetime
    domain: Domain
    section_policy: SectionPolicy
    documents: Documents

    @model_validator(mode="after")
    def check(self):
        if self.created_at.utcoffset() != timedelta(0):
            raise ValueError("UTC required")
        return self


class Constraints(IRRecord):
    min_top_classes: Literal[8]
    max_top_classes: Literal[10]
    forbid_misc_catchall_class: Literal[True]
    subclasses_deferred_to: Literal["O6"]


class Grounding(IRRecord):
    supporting_term_count: NonNegativeInt
    supporting_header_count: NonNegativeInt
    supporting_doc_shas: Annotated[tuple[Digest, ...], Field(min_length=1)]


class TopClass(IRRecord):
    id: Annotated[str, Field(pattern="^sk-cls-[a-f0-9]{16}$")]
    label: Text
    english_label: Text | None = None
    definition: Text
    inclusion_criteria: Text
    exclusion_criteria: Text
    reference_fragment: Text | None = None
    corpus_grounding: Grounding

    @model_validator(mode="after")
    def check(self):
        if any(
            norm(x or "")
            in {
                "其他",
                "其它",
                "其他类",
                "杂项",
                "other",
                "others",
                "misc",
                "miscellaneous",
            }
            for x in (self.label, self.english_label)
        ):
            raise ValueError("catchall forbidden")
        return self


class BackboneRelation(IRRecord):
    id: Annotated[str, Field(pattern="^sk-rel-[a-f0-9]{16}$")]
    label: Text
    english_label: Text | None = None
    domain_class_ids: Refs
    range_class_ids: Refs
    definition: Text
    inverse_label: Text | None = None
    cardinality_hint: Text | None = None


class UnclassifiedPolicy(IRRecord):
    enabled: Literal[True]
    route_to: Literal["unclassified.jsonl"]
    min_mount_confidence: Annotated[float, Field(ge=0, le=1)]
    review_trigger_min_frequency: PositiveInt


class Skeleton(Config):
    config_kind: Literal["skeleton"] = "skeleton"
    scope_version: Version
    scope_digest: Digest
    o1_lite_digest: Digest
    constraints: Constraints
    top_classes: Annotated[tuple[TopClass, ...], Field(min_length=8, max_length=10)]
    backbone_relations: tuple[BackboneRelation, ...]
    unclassified_policy: UnclassifiedPolicy

    @model_validator(mode="after")
    def check(self):
        ids = {x.id for x in self.top_classes}
        for rows in (self.top_classes, self.backbone_relations):
            if len({x.id for x in rows}) != len(rows) or len(
                {norm(x.label) for x in rows}
            ) != len(rows):
                raise ValueError("duplicate skeleton id/label")
        for x in self.backbone_relations:
            if not set(x.domain_class_ids + x.range_class_ids) <= ids:
                raise ValueError(f"{x.id} dangling domain/range")
        return self


ORDER = ("R3_table", "R1_terminology", "R2_normative_clause", "R4_open_fallback")


class Rule(IRRecord):
    id: Text
    category: Text
    enabled: Literal[True]
    match: dict
    target_statement_type: Literal["general", "requirement"]
    target_kind: Literal["definition", "open_statement"] | None = None
    prompt_template_version: Text
    validation: dict[str, bool]
    required_slots: tuple[Text, ...] = ()
    atomic_split_multi_params: bool = False
    atomic_split_per_parameter_cell: bool = False
    preprocessing: dict[str, bool] = Field(default_factory=dict)
    fact_status_by_doc_type: dict[str, str] = Field(default_factory=dict)
    grounding_policy: dict[str, str] = Field(default_factory=dict)


class ExtractionRules(Config):
    config_kind: Literal["extraction_rules"] = "extraction_rules"
    scope_version: Version
    skeleton_version: Version
    skeleton_digest: Digest
    routing_order: Refs
    allow_multi_match: tuple[tuple[str, str], ...]
    rules: tuple[Rule, ...]

    @model_validator(mode="after")
    def check(self):
        rules = {r.id: r for r in self.rules}
        if (
            self.routing_order != ORDER
            or self.allow_multi_match != (ORDER[1:3],)
            or len(self.rules) != 4
            or set(rules) != set(ORDER)
        ):
            raise ValueError("invalid 3+1 routing")
        table, term, clause, fallback = (rules[k] for k in ORDER)
        if (
            not {"subject", "comparator", "modality", "evidence_ids"}
            <= set(clause.required_slots)
            or not {"technical_requirements", "inspection_acceptance"}
            <= set(clause.match.get("zones", ()))
            or "terms_definitions" not in term.match.get("zones", ())
            or table.match.get("unit_kinds") != ["table"]
            or not {"front_matter", "normative_refs"}
            <= set(table.match.get("exclude_zones", ()))
        ):
            raise ValueError("missing required slots or zones")
        for r, category, target in zip(
            (table, term, clause, fallback),
            (
                "parameter_or_inspection_table",
                "terminology",
                "normative_clause",
                "open_fallback",
            ),
            ("requirement", "general", "requirement", "general"),
        ):
            if (
                r.category != category
                or r.target_statement_type != target
                or not r.validation.get("require_exact_quote")
                or not r.match
            ):
                raise ValueError(r.id)
        if (
            term.target_kind != "definition"
            or not term.validation.get("require_label_in_quote")
            or not clause.atomic_split_multi_params
            or not table.atomic_split_per_parameter_cell
            or not clause.validation.get("require_modality_raw_in_quote")
            or not all(
                r.validation.get("require_numbers_in_quote") for r in (clause, table)
            )
        ):
            raise ValueError("missing grounding checks")
        if not all(
            table.preprocessing.get(k)
            for k in (
                "retain_full_header_band",
                "attach_trailing_table_notes",
                "link_continued_tables",
                "flag_no_th_only_td_as_needs_review",
            )
        ):
            raise ValueError(table.id)
        if (
            fallback.target_kind != "open_statement"
            or fallback.match.get("catch_all_in_scope") is not True
            or fallback.fact_status_by_doc_type.get("case_collection")
            != "case_pending_verification"
            or fallback.grounding_policy.get("on_unmatched_skeleton")
            != "send_to_unclassified_backlog"
        ):
            raise ValueError(fallback.id)
        return self


TYPES = {"scope": Scope, "skeleton": Skeleton, "extraction_rules": ExtractionRules}


class ConfigStore:
    def __init__(self, root):
        self.base = root / "configs"
        self.pointer = self.base / "current" / "manifest.json"

    def current(self):
        return json.loads(self.pointer.read_bytes()) if self.pointer.exists() else {}

    def path(self, kind, version):
        if kind not in TYPES or not re.fullmatch(r"v\d+(\.\d+)+", version):
            raise ValueError("bad config key")
        return self.base / "versions" / kind

    def load_config(self, kind, version):
        paths = list(self.path(kind, version).glob(f"{kind}_{version}_*.yaml"))
        if len(paths) != 1:
            raise ValueError(f"missing or ambiguous {kind} {version}")
        data = TYPES[kind].model_validate_json(
            encode(yaml.safe_load(paths[0].read_bytes()))
        )
        if (
            data.version != version
            or paths[0].stem != f"{kind}_{version}_{data.config_digest[:8]}"
        ):
            raise ValueError("config digest mismatch")
        return data

    def stage(self, configs):
        current = self.current()
        staged = {}
        for cfg in configs:
            kind, version = cfg.config_kind, cfg.version
            folder = self.path(kind, version)
            if (
                list(folder.glob(f"{kind}_{version}_*.yaml"))
                and self.load_config(kind, version) != cfg
            ):
                raise ValueError("immutable config version")
            staged[kind] = cfg
            current[kind] = {"version": version, "digest": cfg.config_digest}

        def resolve(k, v):
            return (
                staged[k]
                if k in staged and staged[k].version == v
                else self.load_config(k, v)
            )

        for cfg in configs:
            if isinstance(cfg, Skeleton):
                scope = resolve("scope", cfg.scope_version)
                docs = {d.document_sha256 for d in scope.documents.drafting}
                if (
                    cfg.scope_digest != scope.config_digest
                    or cfg.o1_lite_digest != scope.o1_lite_digest
                    or any(
                        not set(c.corpus_grounding.supporting_doc_shas) <= docs
                        for c in cfg.top_classes
                    )
                ):
                    raise ValueError("scope/grounding mismatch")
            if isinstance(cfg, ExtractionRules):
                sk = resolve("skeleton", cfg.skeleton_version)
                if (
                    sk.config_digest != cfg.skeleton_digest
                    or sk.scope_version != cfg.scope_version
                ):
                    raise ValueError("skeleton mismatch")
        for kind, cfg in staged.items():
            path = (
                self.path(kind, cfg.version)
                / f"{kind}_{cfg.version}_{cfg.config_digest[:8]}.yaml"
            )
            if not path.exists():
                atomic(
                    path,
                    yaml.safe_dump(
                        cfg.model_dump(mode="json"), allow_unicode=True, sort_keys=False
                    ).encode(),
                )
        return current
