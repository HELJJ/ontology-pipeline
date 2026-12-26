"""O6. Local, exact-match CQ plans and O1 validation reports."""

import json
from collections import Counter
from pathlib import Path

from pydantic import Field

from ..builds import identity, validate
from ..contracts import (
    Context,
    Finding,
    Handler,
    Questions,
    Record,
    Request,
    Text,
    Validation,
)
from ..release import fingerprint, read_release, require
from .graph import ALT, CLASS, COVER, DATA, DEF, LABEL, OBJ, TYPE, inspect_graph

VERSION = "o6-1.0"
STATES = ("unverified", "missing_evidence", "answered")


def audit_questions(
    ledger: Path, request: Request, questions: Questions, anchors: dict[str, str]
):
    """Standalone CQ input diagnostic. Never creates a validation stage or infers truth."""
    if request.target != "cq":
        raise ValueError("expected standalone CQ request")
    materials = {
        m.citation: m for m in read_release(ledger, request) if "cq" in m.purposes
    }
    questions = Questions.model_validate_json(questions.model_dump_json())
    if set(anchors) != {q.id for q in questions.items} or len(anchors) != len(
        questions.items
    ):
        raise ValueError("expected one anchor per CQ")
    results = {}
    for q in questions.items:
        require(set(q.evidence) <= materials.keys(), "unknown CQ evidence")
        anchor = anchors[q.id]
        if not anchor.strip() or anchor not in q.question:
            raise ValueError("expected literal CQ anchor")
        matches = tuple(
            ref for ref in q.evidence if anchor in materials[ref].unit.source_text
        )
        results[q.id] = {
            "status": "unverified" if matches else "missing_evidence",
            "reason": "no_graph" if matches else "no_anchor_match",
            "matching_units": [ref.unit_id for ref in matches],
            "source_count": sum(len(materials[ref].unit.sources) for ref in matches),
        }
    return results


class Query(Record):
    """A reviewed ABox pattern or exact TBox definition lookup."""

    cq_id: Text
    predicate: str = Field(
        pattern=r"^(rdf:type|skos:definition|urn:o4:property:[a-f0-9]{64})$"
    )
    subject: str | None = Field(
        default=None, pattern=r"^urn:(o5:instance|o4:class):[a-f0-9]{64}$"
    )
    object: Text | None = Field(default=None, max_length=4096)


def _select(rows, plan):
    return tuple(
        row
        for row in rows
        if row.predicate == plan.predicate
        and (plan.subject is None or plan.subject == row.subject)
        and (plan.object is None or plan.object == row.object)
    )


def _answer(q, plan, schema, abox):
    if plan is None:
        return "unverified", "no_plan", ()
    if schema is None:
        return "unverified", "invalid_graph", ()
    if plan.predicate == DEF:
        if (
            not plan.subject
            or CLASS not in schema.values(plan.subject, TYPE)
            or q.id not in schema.values(plan.subject, COVER)
        ):
            return "unverified", "unmapped_pattern", ()
        hits = tuple(
            row
            for row in schema.values(plan.subject, DEF).values()
            if (plan.object is None or row.object == plan.object)
            and set(q.evidence).intersection(row.evidence)
        )
        if not hits:
            return "missing_evidence", "no_explicit_match", ()
        return "answered", "explicit_match", hits
    if plan.subject and not plan.subject.startswith("urn:o5:instance:"):
        return "unverified", "expected_instance", ()
    node = plan.object if plan.predicate == TYPE else plan.predicate
    if q.id not in schema.values(node, COVER):
        return "unverified", "unmapped_pattern", ()
    if plan.predicate == TYPE and "owl:Class" not in schema.values(node, TYPE):
        return "unverified", "expected_class", ()
    if plan.predicate != TYPE and not {OBJ, DATA}.intersection(
        schema.values(node, TYPE)
    ):
        return "unverified", "expected_property", ()
    hits = tuple(
        row
        for row in _select(abox.items, plan)
        if set(q.evidence).intersection(row.evidence)
    )
    if not hits:
        return "missing_evidence", "no_explicit_match", ()
    return "answered", "explicit_match", hits


def _check_context(ledger, ctx):
    if (
        ctx.stage != "validation"
        or ctx.stage not in ctx.request.stages
        or tuple(step.stage for step in ctx.previous) != ("terms", "cq", "tbox", "abox")
    ):
        raise ValueError("expected O1 validation inputs")
    current = read_release(ledger, ctx.request)
    require(
        ctx.materials == current and ctx.build_id == identity(ctx.request, current),
        "stale validation inputs",
    )
    for index, step in enumerate(ctx.previous):
        validate(
            ctx.model_copy(
                update={"stage": step.stage, "previous": ctx.previous[:index]}
            ),
            step,
        )


def _check_evidence(ctx, schema, error):
    materials = {m.citation: m for m in ctx.materials}
    for step in ctx.previous:
        for item in step.items:
            for ref in item.evidence:
                m = materials[ref]
                purpose = step.stage
                if purpose == "abox":
                    purpose = "cq"
                    if (
                        item.predicate in (LABEL, ALT)
                        or DATA in schema.values(item.predicate, TYPE)
                    ) and item.object not in m.unit.source_text:
                        error(item, "ungrounded_text")
                        break
                elif purpose == "tbox":
                    if item.predicate == COVER:
                        continue  # exact union checked by inspect_graph
                    purpose = "terms"
                if purpose not in m.purposes:
                    error(item, "wrong_purpose")
                    break


def _report(ctx, plans, progress):
    terms, questions, tbox, abox = ctx.previous
    if plans.keys() - {q.id for q in questions.items}:
        raise ValueError("unknown query CQ")
    findings = []

    def record(item, severity, code, linked=(), **details):
        payload = {"code": code, "related": [x.id for x in linked], **details}
        findings.append(
            Finding(
                id="urn:o6:finding:" + fingerprint([len(findings), item.id, payload]),
                severity=severity,
                target=item.id,
                message=json.dumps(payload, ensure_ascii=False, sort_keys=True),
                evidence=tuple(
                    dict.fromkeys(c for x in (item, *linked) for c in x.evidence)
                ),
            )
        )

    def error(item, code, *linked):
        record(item, "error", code, linked)

    schema, _ = inspect_graph(terms, questions, tbox, abox, error)
    progress(50)
    _check_evidence(ctx, schema, error)
    progress(70)
    valid = not findings
    states = Counter()
    for q in questions.items:
        plan = plans.get(q.id)
        state, reason, hits = _answer(q, plan, schema if valid else None, abox)
        states[state] += 1
        record(
            q,
            "info" if state == "answered" else "warning",
            "cq",
            hits,
            status=state,
            reason=reason,
            query=plan.model_dump() if plan else None,
            answers=[[row.subject, row.predicate, row.object] for row in hits],
        )
    totals = Counter(i.severity for i in findings)
    checks = (
        "structure",
        "constraints",
        "evidence",
        "cq",
        *(f"{stage.stage}={len(stage.items)}" for stage in ctx.previous),
        *(f"cq.{k}={states[k]}" for k in STATES),
        *(f"{k}={totals[k]}" for k in ("error", "warning", "info")),
    )
    return Validation(
        schema_version="1.0",
        stage="validation",
        checks=checks,
        evidence=tuple(
            dict.fromkeys(
                c for step in ctx.previous for item in step.items for c in item.evidence
            )
        ),
        items=tuple(findings),
    )


def make_handler(ledger: Path, queries: tuple[Query, ...] = ()) -> Handler:
    plans = {}
    for raw in queries:
        plan = Query.model_validate_json(raw.model_dump_json())
        if plan.cq_id in plans:
            raise ValueError("duplicate query CQ")
        plans[plan.cq_id] = plan

    def handler(context: Context, progress) -> Validation:
        ctx = Context.model_validate_json(context.model_dump_json())
        _check_context(ledger, ctx)
        progress(10)
        result = _report(ctx, plans, progress)
        validate(ctx, result)
        progress(99)
        return result

    return handler
