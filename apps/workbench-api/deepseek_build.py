"""Per-submission DeepSeek capability. No persisted credentials or auto-resume."""

import sqlite3
from contextlib import closing
from uuid import uuid4

from pydantic import SecretStr

from scripts.deepseek_ontology import MODEL, DeepSeek
from src.ontology import abox, cq, tbox, validation
from src.ontology.contracts import Request
from src.ontology.release import fingerprint, read_release, require
from src.ontology.validation.graph import DEF, LABEL


def submit(service, documents, target, key: SecretStr):
    require(target != "terms", "local only")
    client = DeepSeek(api_key=key)
    jobs = service.jobs
    request = Request(
        schema_version="1.0",
        documents=tuple(documents),
        target=target,
        config_digest=fingerprint([service.digest, MODEL, uuid4().hex]),
    )
    request = Request.model_validate_json(request.model_dump_json())
    materials = read_release(jobs.ledger, request)
    joint = [
        m for m in materials if {"rag", "cq"} <= set(m.purposes) and m.unit.text.strip()
    ]
    require(
        joint
        and all(
            any(m.release.document_sha256 == d.document_sha256 for m in joint)
            or (
                target != "cq"
                and any(
                    m.release.document_sha256 == d.document_sha256
                    and "terms" in m.purposes
                    for m in materials
                )
            )
            for d in documents
        ),
        "no joint release",
    )
    joint.sort(key=lambda m: "terms" not in m.purposes)
    chosen = joint[:10]
    scope = cq.Scope(
        topic="文档中的术语定义与约束",
        per_excerpt=True,
        cleared=tuple(
            cq.Excerpt(citation=m.citation, text=m.unit.text[:400].strip())
            for m in chosen
        ),
    )
    sources = frozenset(
        m.unit_id
        for m in chosen
        if m.unit.source_text.strip() and len(m.unit.source_text) <= 3600
    )

    def authorize(ctx, prompt):
        return (
            ctx.request == request
            and ctx.build_id == state.build_id
            and ctx.stage in ("cq", "tbox", "abox")
            and 0 < len(prompt) <= 16000
        )

    def record(key, model):
        current = jobs.status(key)
        require(
            key == state.build_id
            and model == MODEL
            and current.status == "running"
            and current.request == request
            and jobs.materials(key) == materials,
            "no permission",
        )
        with closing(sqlite3.connect(jobs.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            require(
                db.execute(
                    "SELECT count(*) FROM calls WHERE build_id=?", (key,)
                ).fetchone()[0]
                < 12,
                "call budget exceeded",
            )
            db.execute(
                "INSERT INTO calls(build_id,stage,model) VALUES(?,?,?)",
                (key, current.stage, model),
            )

    class Questions(cq.CQHandler):
        def _generate(self, context, prompt):
            require(authorize(context, prompt), "no permission")
            record(context.build_id, MODEL)
            return client.generate(prompt, cq.Response), (MODEL,)

    def validate(ctx, progress):
        terms, questions, schema, _ = ctx.previous
        plans = []
        for q in questions.items:
            labels = {
                t.label
                for t in terms.items
                if t.id in q.term_ids
                and t.label in q.question
                and t.evidence == q.evidence
            }
            subjects = {
                a.subject
                for a in schema.items
                if a.predicate == LABEL and a.object in labels
            }
            if len(subjects) == 1 and "定义" in q.question:
                plans.append(
                    validation.Query(cq_id=q.id, subject=subjects.pop(), predicate=DEF)
                )
        return validation.make_handler(jobs.ledger, tuple(plans))(ctx, progress)

    options = {
        "model": MODEL,
        "client": client,
        "authorize": authorize,
        "record_call": record,
    }
    handlers = dict(
        service.handlers,
        cq=Questions(client, scope, service.root / "drafts"),
        tbox=tbox.make_handler(jobs.ledger, **options),
        abox=abox.make_handler(jobs.ledger, source_ids=sources, **options),
        validation=validate,
    )
    state = jobs.submit(request)
    service.pool.submit(jobs.run, state.build_id, handlers)
    return state
