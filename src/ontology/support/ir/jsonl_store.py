import json
import os
import re
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from filelock import FileLock
from pydantic import TypeAdapter

from .base import APPROVED, EvidenceIntegrityError
from .config_store import TYPES, ConfigStore, atomic, encode
from .models import (
    Concept,
    Evidence,
    OntologyElement,
    RequirementStatement,
    Statement,
    UnclassifiedItem,
)
from .review import ReviewRecord, project, status

ADAPTERS = {
    k: TypeAdapter(v)
    for k, v in {
        "evidence": Evidence,
        "statements": Statement,
        "concepts": Concept,
        "unclassified": UnclassifiedItem,
        "elements": OntologyElement,
        "review_records": ReviewRecord,
    }.items()
}
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def audit(row, sources):
    reasons = list(row.review_reasons)
    quotes = [s.quote for s in sources]
    if isinstance(row, RequirementStatement):
        if any(s.fact_status == "case_pending_verification" for s in sources):
            raise EvidenceIntegrityError("case is not normative")
        numbers = {n for q in quotes for n in NUMBER.findall(q)}
        if row.value and not set(NUMBER.findall(row.value.raw_text)) <= numbers:
            reasons.append("number_not_in_quote")
        if row.value:
            raw_numbers = {Decimal(n) for n in NUMBER.findall(row.value.raw_text)}
            for field in (
                "scalar",
                "min_value",
                "max_value",
                "nominal",
                "plus_tol",
                "minus_tol",
            ):
                value = getattr(row.value, field)
                if (
                    type(value) in (float, int)
                    and not (field == "nominal" and value == 0)
                    and abs(Decimal(str(value))) not in raw_numbers
                ):
                    reasons.append("number_not_in_quote")
        if row.modality_raw and not any(row.modality_raw in q for q in quotes):
            reasons.append("modality_not_in_quote")
        if row.modality != "unspecified" and not row.modality_raw:
            reasons.append("missing_modality_raw")
        for s in sources:
            if s.unit_kind == "table":
                if not s.table_context:
                    raise EvidenceIntegrityError("missing headers")
                if s.table_context.no_th_only_td or (
                    "<td" in "".join(s.table_context.headers)
                    and "<th" not in "".join(s.table_context.headers)
                ):
                    reasons.append("ambiguous_table_header")
    elif row.kind == "definition" and not all(
        any(part in q for q in quotes) for part in (row.subject, row.object)
    ):
        raise EvidenceIntegrityError("definition not in quote")
    if reasons:
        return row.model_copy(
            update={
                "extraction_status": "needs_review",
                "review_reasons": tuple(dict.fromkeys(reasons)),
            }
        )
    return row


class JsonlRepository:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = FileLock(str(self.root / ".ir.lock"))
        self.configs = ConfigStore(self.root)

    def _path(self, name):
        return (
            self.root
            / ("reviews" if name == "review_records" else "ir")
            / (name + ".jsonl")
        )

    def _read(self, name):
        path = self._path(name)
        if not path.exists():
            return
        seen = set()
        with path.open("rb") as f:
            for line in f:
                item = ADAPTERS[name].validate_json(line)
                if name == "elements" and "content_digest" not in json.loads(line):
                    raise ValueError("corrupt element digest")
                key = item.review_id if name == "review_records" else item.id
                if key in seen:
                    raise ValueError("duplicate id " + key)
                seen.add(key)
                yield item

    def _manifest(self):
        files = {}
        for name in ADAPTERS:
            path = self._path(name)
            if name == "review_records" or not path.exists():
                continue
            blob = path.read_bytes()
            files[path.name] = {
                "count": blob.count(b"\n"),
                "sha256": sha256(blob).hexdigest(),
            }
        docs = sorted(
            {(x.document_sha256, x.result_sha256) for x in self.iter_evidences()}
        )
        atomic(
            self.root / "ir" / "manifest.json",
            encode(
                {"files": files, "documents": docs, "configs": self.configs.current()}
            ),
        )

    def _put(self, name, items):
        with self.lock:
            sources = (
                {} if name == "evidence" else {e.id: e for e in self.iter_evidences()}
            )
            statements = (
                {s.id: s for s in self.iter_statements()}
                if name in ("concepts", "unclassified")
                else {}
            )
            seen = set()
            lines = []
            for raw in items:
                data = (
                    raw.model_dump(mode="json") if hasattr(raw, "model_dump") else raw
                )
                if name != "evidence" and not data.get("evidence_ids"):
                    raise EvidenceIntegrityError("missing evidence_ids")
                if name == "elements" and hasattr(raw, "model_dump"):
                    data.pop("content_digest", None)
                row = ADAPTERS[name].validate_json(encode(data))
                if row.id in seen:
                    raise ValueError("duplicate id " + row.id)
                seen.add(row.id)
                if name != "evidence":
                    if not set(row.evidence_ids) <= sources.keys():
                        raise EvidenceIntegrityError(row.id)
                    if name == "statements":
                        row = audit(row, [sources[k] for k in row.evidence_ids])
                    if name in ("concepts", "unclassified") and (
                        not set(row.statement_ids) <= statements.keys()
                        or set(row.evidence_ids)
                        != {
                            e
                            for k in row.statement_ids
                            for e in statements[k].evidence_ids
                        }
                    ):
                        raise EvidenceIntegrityError("statement provenance mismatch")
                    if name == "concepts":
                        if not row.derivation.skeleton_version:
                            raise ValueError("missing skeleton version")
                        sk = self.load_config(
                            "skeleton", row.derivation.skeleton_version
                        )
                        if (
                            row.skeleton_anchor_id
                            not in {
                                c.id for c in sk.top_classes + sk.backbone_relations
                            }
                            or row.mount_confidence
                            < sk.unclassified_policy.min_mount_confidence
                        ):
                            raise ValueError("send to unclassified")
                data = row.model_dump(mode="json")
                if name == "elements":
                    data["content_digest"] = row.content_digest
                    if data["review_status"] != "draft":
                        data["review_status"] = "pending_review"
                lines.append(
                    json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
                    + b"\n"
                )
            if name == "evidence":
                for other in ("statements", "concepts", "unclassified", "elements"):
                    if any(not set(x.evidence_ids) <= seen for x in self._read(other)):
                        raise EvidenceIntegrityError("would orphan " + other)
            atomic(self._path(name), b"".join(lines))
            self._manifest()
            return len(lines)

    def put_evidences(self, items):
        return self._put("evidence", items)

    def put_statements(self, items):
        return self._put("statements", items)

    def put_concepts(self, items):
        return self._put("concepts", items)

    def put_unclassified(self, items):
        return self._put("unclassified", items)

    def put_elements(self, items):
        return self._put("elements", items)

    def iter_evidences(self, *, document_sha256=None):
        return (
            e
            for e in self._read("evidence")
            if document_sha256 is None or e.document_sha256 == document_sha256
        )

    def get_evidence(self, evidence_id):
        return next((e for e in self.iter_evidences() if e.id == evidence_id), None)

    def has_evidences(self, evidence_ids):
        return set(evidence_ids) <= {e.id for e in self.iter_evidences()}

    def iter_statements(self, *, statement_type=None, extraction_status=None):
        return (
            s
            for s in self._read("statements")
            if statement_type in (None, s.statement_type)
            and extraction_status in (None, s.extraction_status)
        )

    def iter_concepts(self, *, skeleton_anchor_id=None):
        return (
            c
            for c in self._read("concepts")
            if skeleton_anchor_id in (None, c.skeleton_anchor_id)
        )

    def iter_unclassified(self):
        return self._read("unclassified")

    def iter_elements(self, *, only_approved=False, element_type=None):
        reviews = self._latest("ontology_element")
        for item in self._read("elements"):
            if element_type not in (None, item.type):
                continue
            result = project(item, reviews.get(item.id))
            if not only_approved or result.review_status in APPROVED:
                yield result

    def iter_reviews(self, *, target_type=None):
        with self.lock:
            rows = list(self._read("review_records"))
        return (r for r in rows if target_type in (None, r.target_type))

    def _latest(self, target_type):
        rows = sorted(
            self.iter_reviews(target_type=target_type),
            key=lambda r: (r.reviewed_at, r.sequence_no),
        )
        return {r.target_id: r for r in rows}

    def latest_review(self, target_type, target_id):
        return self._latest(target_type).get(target_id)

    def review_status(self, target_type, item):
        return status(item, self.latest_review(target_type, item.id))

    def review_view(self, target_type, item):
        """Retain the reviewed ID even when edits affect a candidate's identity."""
        record = self.latest_review(target_type, item.id)
        state = status(item, record)
        if target_type == "ontology_element":
            return state, project(item, record).model_dump(mode="json")
        data = item.model_dump(mode="json")
        if state == "edited":
            data.update(record.edits)
        return state, data

    def active_configs(self):
        return {kind: self.current_config(kind) for kind in self.configs.current()}

    def append_reviews(self, records):
        return self.commit_reviews(records, ())

    def commit_reviews(self, records, configs):
        with self.lock:
            existing = list(self.iter_reviews())
            seen = {r.review_id for r in existing}
            rows = []
            elements = None
            for raw in records:
                r = ReviewRecord.model_validate_json(raw.model_dump_json())
                if r.review_id in seen:
                    raise ValueError("duplicate review")
                if r.target_type == "ontology_element":
                    if elements is None:
                        elements = {e.id: e for e in self._read("elements")}
                    item = elements.get(r.target_id)
                    if not item or item.content_digest != r.target_content_digest:
                        raise ValueError("unknown/stale element")
                    project(item, r)
                seen.add(r.review_id)
                rows.append(r.model_dump_json().encode() + b"\n")
            current = self.configs.stage(configs)
            if rows:
                path = self._path("review_records")
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("ab") as f:
                    f.write(b"".join(rows))
                    f.flush()
                    os.fsync(f.fileno())
            if configs:
                atomic(self.configs.pointer, encode(current))
                self._manifest()
            return len(rows)

    def save_config(self, kind, version, data):
        cfg = TYPES[kind].model_validate_json(data.model_dump_json())
        if cfg.version != version:
            raise ValueError("version mismatch")
        self.commit_reviews((), (cfg,))
        return cfg.config_digest

    def load_config(self, kind, version):
        return self.configs.load_config(kind, version)

    def current_config(self, kind):
        ref = self.configs.current()[kind]
        cfg = self.load_config(kind, ref["version"])
        if cfg.config_digest != ref["digest"]:
            raise ValueError("stale config pointer")
        return cfg
