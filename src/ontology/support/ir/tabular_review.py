"""Review batches are compared with both the original export and the current IR."""

import csv
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Protection
from openpyxl.worksheet.datavalidation import DataValidation

from .base import fingerprint, identifier, norm
from .config_store import (
    BackboneRelation,
    Drafting,
    Excluded,
    Holdout,
    TopClass,
    atomic,
    encode,
)
from .models import Concept
from .review import ReviewRecord

KINDS = {
    "top_classes": "skeleton_class",
    "backbone_relations": "skeleton_relation",
    "scope_documents": "scope_document",
    "extraction_rules_preview": "extraction_rule",
    "concepts": "concept",
    "unclassified_backlog": "unclassified",
}
READ = (
    "target_id",
    "target_content_digest",
    "source_doc",
    "section_path",
    "quote_preview",
    "evidence_ids",
    "label",
    "definition",
    "details",
)
EDIT = {
    "top_classes": (
        "label",
        "definition",
        "inclusion_criteria",
        "exclusion_criteria",
        "corpus_grounding",
    ),
    "backbone_relations": (
        "label",
        "definition",
        "domain_class_ids",
        "range_class_ids",
    ),
    "scope_documents": (
        "role",
        "selection_reason",
        "holdout_purpose",
        "exclude_reason",
        "detail",
    ),
    "extraction_rules_preview": (),
    "concepts": ("label", "definition", "aliases", "skeleton_anchor"),
    "unclassified_backlog": ("skeleton_anchor", "proposed_skeleton_change"),
}
DECISIONS = ("approved", "edited", "rejected", "deferred")


def header(sheet):
    return (
        ["[只读]" + k for k in READ]
        + ["decision"]
        + ["edited_" + k for k in EDIT[sheet]]
        + ["reviewer", "reason"]
    )


def snapshot(repo, kind, coverage):
    sources = {e.id: e for e in repo.iter_evidences()}
    configs = {}
    if kind == "skeleton":
        scope, sk, rules = (
            repo.current_config(k) for k in ("scope", "skeleton", "extraction_rules")
        )
        if (
            sk.scope_digest != scope.config_digest
            or rules.skeleton_digest != sk.config_digest
        ):
            raise ValueError("stale configuration")
        configs = {c.config_kind: c.config_digest for c in (scope, sk, rules)}
        groups = {
            "scope_documents": [
                dict(d, role=r)
                for r, docs in scope.documents.model_dump(mode="json").items()
                for d in docs
            ],
            "top_classes": sk.model_dump(mode="json")["top_classes"],
            "backbone_relations": sk.model_dump(mode="json")["backbone_relations"],
            "extraction_rules_preview": [
                dict(d, coverage=coverage.get(d["id"]))
                for d in rules.model_dump(mode="json")["rules"]
            ],
        }
    elif kind == "concepts":
        groups = {
            "concepts": [x.model_dump(mode="json") for x in repo.iter_concepts()],
            "unclassified_backlog": [
                x.model_dump(mode="json") for x in repo.iter_unclassified()
            ],
        }
        if "skeleton" in repo.configs.current():
            configs["skeleton"] = repo.current_config("skeleton").config_digest
    else:
        raise ValueError(kind)
    sheets = {}
    for sheet, rows in groups.items():
        sheets[sheet] = []
        for d in rows:
            refs = d.get("evidence_ids", [])
            e = sources[refs[0]] if refs else None
            key = d.get("id", d.get("document_sha256"))
            if kind == "skeleton":
                if key in coverage.get("source_check", {}):
                    d = {**d, "source_support": coverage["source_check"][key]}
                for field in ("review_notices", "reference_candidates"):
                    if leads := coverage.get(field, {}).get(key):
                        d = {**d, field: leads}
            details = json.dumps(d, ensure_ascii=False, sort_keys=True)
            cells = [
                key,
                fingerprint(d),
                e.document_sha256 if e else d.get("filename", ""),
                " / ".join(e.section_path) if e else "",
                e.quote[:300] if e else "",
                ",".join(refs),
                d.get("label")
                or d.get("canonical_label")
                or d.get("surface_label")
                or d.get("category", ""),
                d.get("definition", ""),
                details,
            ]
            if any(len(c) > 32767 for c in cells):
                raise ValueError(f"{sheet} {key} cell too long")
            sheets[sheet].append(cells)
    return {
        "kind": kind,
        "configs": configs,
        "sheets": sheets,
        "coverage": coverage,
        "review_digest": fingerprint(
            [
                r.review_id
                for r in repo.iter_reviews()
                if r.target_type in {KINDS[s] for s in sheets}
            ]
        ),
    }


def export_review(repo, kind="skeleton", fmt="xlsx", *, coverage=None):
    if fmt not in ("xlsx", "csv"):
        raise ValueError(fmt)
    with repo.lock:
        batch = uuid4().hex
        meta = snapshot(repo, kind, coverage or {})
        folder = repo.root / "reviews" / "exports" / batch
        folder.mkdir(parents=True)
        atomic(folder / "batch.json", encode(meta))
        book = Workbook()
        book.remove(book.active)
        for sheet, rows in meta["sheets"].items():
            fields = header(sheet)
            grid = [fields] + [r + [""] * (len(fields) - len(READ)) for r in rows]
            if fmt == "csv":
                stream = io.StringIO(newline="")
                csv.writer(stream).writerows(grid)
                atomic(folder / (sheet + ".csv"), stream.getvalue().encode("utf-8-sig"))
                continue
            ws = book.create_sheet(sheet)
            ws.freeze_panes = "G2"
            ws.protection.sheet = True
            ws.protection.insertRows = False
            validation = DataValidation(
                type="list",
                formula1='"' + ",".join(DECISIONS) + '"',
                showErrorMessage=True,
            )
            ws.add_data_validation(validation)
            validation.add(f"J2:J{len(grid) + 32}")
            for row in grid:
                ws.append(row)
            for cells in ws.iter_rows(
                max_row=len(grid)
                + (10 if sheet in ("top_classes", "backbone_relations") else 0)
            ):
                for cell in cells:
                    if cell.value is not None:
                        cell.data_type = "s"
                    if cell.column > len(READ) and cell.row > 1:
                        cell.protection = Protection(locked=False)
                    if cell.row == 1:
                        ws.column_dimensions[cell.column_letter].width = 28
        if fmt == "xlsx":
            book.save(folder / "review.xlsx")
            return folder / "review.xlsx"
        return folder


def read_files(path, sheets):
    if path.is_dir():
        blobs = {k + ".csv": (path / (k + ".csv")).read_bytes() for k in sheets}
        return {
            k: list(
                csv.reader(
                    io.StringIO(blobs[k + ".csv"].decode("utf-8-sig"), newline="")
                )
            )
            for k in sheets
        }, blobs
    blob = path.read_bytes()
    wb = load_workbook(io.BytesIO(blob), read_only=True)
    try:
        if set(wb.sheetnames) != set(sheets):
            raise ValueError("unexpected workbook sheets")
        return {
            k: [["" if c is None else str(c) for c in row] for row in wb[k].values]
            for k in sheets
        }, {"review.xlsx": blob}
    finally:
        wb.close()


def changes(sheet, row):
    edits = {}
    for field in EDIT[sheet]:
        value = row["edited_" + field].strip()
        if not value:
            continue
        if field in ("aliases", "domain_class_ids", "range_class_ids"):
            value = [x.strip() for x in value.split(",") if x.strip()]
        if field == "corpus_grounding":
            value = json.loads(value)
        key = {
            "label": "canonical_label" if sheet == "concepts" else "label",
            "skeleton_anchor": "skeleton_anchor_id",
        }.get(field, field)
        edits[key] = value
    return edits


def bump(cfg, decision, **updates):
    prefix, n = cfg.version.rsplit(".", 1)
    data = dict(
        cfg.model_dump(mode="json"),
        version=f"{prefix}.{int(n) + 1}",
        review_status=decision,
        **updates,
    )
    return type(cfg).model_validate_json(encode(data))


def revised_configs(repo, accepted, decision):
    docs = {r: [] for r in ("drafting", "holdout", "excluded")}
    for d in accepted["scope_documents"]:
        role = d.pop("role")
        docs[role].append(d)
    scope = bump(repo.current_config("scope"), decision, documents=docs)
    sk = bump(
        repo.current_config("skeleton"),
        decision,
        scope_version=scope.version,
        scope_digest=scope.config_digest,
        top_classes=accepted["top_classes"],
        backbone_relations=accepted["backbone_relations"],
    )
    rules = bump(
        repo.current_config("extraction_rules"),
        decision,
        scope_version=scope.version,
        skeleton_version=sk.version,
        skeleton_digest=sk.config_digest,
    )
    return scope, sk, rules


def import_review(repo, path, *, batch_id=None):
    path = Path(path)
    batch = batch_id or (path.name if path.is_dir() else path.parent.name)
    if not re.fullmatch("[a-f0-9]{32}", batch):
        raise ValueError("batch_id required")
    with repo.lock:
        meta = json.loads(
            (repo.root / "reviews" / "exports" / batch / "batch.json").read_bytes()
        )
        if meta != snapshot(repo, meta["kind"], meta["coverage"]):
            raise ValueError("stale export")
        if any(r.batch_id == batch for r in repo.iter_reviews()):
            raise ValueError("already imported")
        sheets = meta["sheets"]
        grids, blobs = read_files(path, sheets)
        now = datetime.now(timezone.utc)
        records = []
        accepted = {k: [] for k in sheets}
        locations = {}
        labels = set()
        for sheet, rows in sheets.items():
            grid = grids[sheet]
            fields = header(sheet)
            if not grid or grid[0] != fields:
                raise ValueError(f"{sheet}:1 header")
            if len(grid) - 1 < len(rows):
                raise ValueError(f"{sheet}:{len(grid) + 1} missing row")
            for i, cells in enumerate(grid[1:], 2):
                location = f"{sheet}:{i}"
                try:
                    new = i > len(rows) + 1
                    if new and not any(cells):
                        continue
                    if len(cells) != len(fields):
                        raise ValueError("column count")
                    if not new and cells[: len(READ)] != rows[i - 2]:
                        raise ValueError("read-only target_id or content changed")
                    if new and (
                        sheet not in ("top_classes", "backbone_relations")
                        or any(cells[: len(READ)])
                    ):
                        raise ValueError("unexpected row")
                    row = dict(zip(fields, cells))
                    decision = row["decision"]
                    if decision not in DECISIONS or (
                        meta["kind"] == "skeleton" and decision == "deferred"
                    ):
                        raise ValueError("invalid/unresolved decision")
                    if (
                        sheet in ("extraction_rules_preview", "scope_documents")
                        and decision == "rejected"
                    ):
                        raise ValueError("unresolved O2 blocker")
                    edits = changes(sheet, row)
                    original = {} if new else json.loads(row["[只读]details"])
                    if new and decision != "edited":
                        raise ValueError("new row needs edits")
                    if edits and all(original.get(k) == v for k, v in edits.items()):
                        raise ValueError("unchanged edits")
                    d = original | edits
                    if meta["kind"] == "skeleton":
                        # Evidence stays in the reviewed digest, not in configuration models.
                        d.pop("source_support", None)
                        d.pop("review_notices", None)
                        d.pop("reference_candidates", None)
                    if new:
                        d["id"] = identifier(
                            "sk-cls" if sheet == "top_classes" else "sk-rel",
                            norm(d["label"]),
                        )
                    key = d.get("id", d.get("document_sha256"))
                    if (sheet, key) in locations:
                        raise ValueError("duplicate id")
                    locations[sheet, key] = location
                    if sheet in ("top_classes", "backbone_relations"):
                        (
                            TopClass if sheet == "top_classes" else BackboneRelation
                        ).model_validate_json(encode(d))
                    if sheet == "concepts":
                        Concept.model_validate_json(encode({**d, "id": ""}))
                    if "skeleton_anchor_id" in edits:
                        sk = repo.current_config("skeleton")
                        if edits["skeleton_anchor_id"] not in {
                            x.id for x in sk.top_classes + sk.backbone_relations
                        }:
                            raise ValueError("unknown anchor")
                    if sheet == "scope_documents" and "role" in edits:
                        role = d["role"]
                        if original["role"] == "excluded" or role not in (
                            "excluded",
                            "drafting",
                            "holdout",
                        ):
                            raise ValueError("requires O2 redraft")
                        if role == "excluded":
                            d = {
                                k: d[k]
                                for k in (
                                    "role",
                                    "document_sha256",
                                    "filename",
                                    "exclude_reason",
                                    "detail",
                                )
                            }
                        else:
                            d.pop(
                                "selection_reason"
                                if role == "holdout"
                                else "holdout_purpose",
                                None,
                            )
                    if sheet == "scope_documents":
                        model = {
                            "drafting": Drafting,
                            "holdout": Holdout,
                            "excluded": Excluded,
                        }[d["role"]]
                        model.model_validate_json(
                            encode({k: v for k, v in d.items() if k != "role"})
                        )
                    if decision in ("approved", "edited"):
                        if sheet in ("top_classes", "backbone_relations"):
                            label = (sheet, norm(d["label"]))
                            if label in labels:
                                raise ValueError("duplicate label")
                            labels.add(label)
                        accepted[sheet].append(d)
                    records.append(
                        ReviewRecord(
                            target_type=KINDS[sheet],
                            target_id=key,
                            target_content_digest=fingerprint(d if new else original),
                            decision=decision,
                            edits=edits,
                            reviewer=row["reviewer"],
                            reviewed_at=now,
                            sequence_no=len(records),
                            source_channel="table_import",
                            batch_id=batch,
                            reason=row["reason"] or None,
                        )
                    )
                except (ValueError, KeyError, TypeError) as exc:
                    raise ValueError(f"{location} {exc}") from exc
        configs = ()
        if meta["kind"] == "skeleton":
            classes = accepted["top_classes"]
            if not 8 <= len(classes) <= 10:
                offenders = [
                    i
                    for i, r in enumerate(grids["top_classes"][1:], 2)
                    if r[len(READ)] == "rejected"
                ]
                location = (
                    locations["top_classes", classes[10]["id"]]
                    if len(classes) > 10
                    else f"top_classes:{offenders[0]}"
                )
                raise ValueError(f"{location} expected 8–10")
            drafting = {
                d["document_sha256"]
                for d in accepted["scope_documents"]
                if d["role"] == "drafting"
            }
            for cls in classes:
                if not set(cls["corpus_grounding"]["supporting_doc_shas"]) <= drafting:
                    raise ValueError(
                        locations["top_classes", cls["id"]] + " non-drafting grounding"
                    )
            for rel in accepted["backbone_relations"]:
                if not set(rel["domain_class_ids"] + rel["range_class_ids"]) <= {
                    c["id"] for c in classes
                }:
                    raise ValueError(
                        locations["backbone_relations", rel["id"]]
                        + " dangling domain/range"
                    )
            if any(
                rule["match"].get("source_policy")
                for rule in accepted["extraction_rules_preview"]
            ):
                support = meta["coverage"].get("source_check", {})
                if drafting != {
                    d.document_sha256
                    for d in repo.current_config("scope").documents.drafting
                }:
                    raise ValueError("source change requires O2 redraft")
                for sheet in ("top_classes", "backbone_relations"):
                    for obj in accepted[sheet]:
                        if not support.get(obj["id"], {}).get("core"):
                            raise ValueError(
                                locations[sheet, obj["id"]]
                                + " no core evidence; requires O2 redraft"
                            )
            configs = revised_configs(
                repo,
                accepted,
                "edited"
                if any(r.decision != "approved" for r in records)
                else "approved",
            )
        count = repo.commit_reviews(records, configs)
        for name, blob in blobs.items():
            atomic(repo.root / "reviews" / "imports" / batch / name, blob)
        return count
