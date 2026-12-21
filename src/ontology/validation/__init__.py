"""O6. Local, exact-match CQ plans and O1 validation reports."""

import json
from collections import Counter
from pathlib import Path

from pydantic import Field

from ..builds import identity, validate
from ..contracts import Context, Finding, Handler, Record, Text, Validation
from ..release import fingerprint, read_release, require
from .graph import ALT, COVER, DATA, LABEL, OBJ, TYPE, inspect_graph

VERSION = "o6-1.0"
STATES = ("unverified", "missing_evidence", "answered")


class Query(Record):
    """An approved mapping to one explicit ABox triple pattern."""

    cq_id: Text
    predicate: str = Field(pattern=r"^(rdf:type|urn:o4:property:[a-f0-9]{64})$")
    subject: str | None = Field(default=None, pattern=r"^urn:o5:instance:[a-f0-9]{64}$")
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
    node = plan.object if plan.predicate == TYPE else plan.predicate
    if q.id not in schema.values(node, COVER):
        return "unverified", "unmapped_pattern", ()
    if plan.predicate == TYPE and "owl:Class" not in schema.values(node, TYPE):
        return "unverified", "expected_class", ()
    if plan.predicate != TYPE and not {OBJ, DATA}.intersection(
        schema.values(node, TYPE)
    ):
        return "unverified", "expected_property", ()
    hits = _select(abox.items, plan)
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
                        continue  # union of term and CQ references checked against both inputs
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
