"""Per-submission DeepSeek capability. No persisted credentials or auto-resume."""

import sqlite3
from contextlib import closing
from uuid import uuid4

from pydantic import SecretStr

from scripts.deepseek_ontology import MODEL, DeepSeek
from src.ontology import abox, cq, tbox, validation
from src.ontology.builds import identity
from src.ontology.contracts import Request
from src.ontology.release import fingerprint, read_release, require
from src.ontology.validation.graph import DEF, LABEL

REMOTE = ("cq", "tbox", "abox")


def digest(service, mode, operation):
    return fingerprint(["plans-v1", service.digest, MODEL, mode, operation])


def compatible(service, state):
    return state.request.config_digest == (
        digest(service, state.mode, state.operation) if state.mode else service.digest
    )


def needs_consent(mode, stages):
    return any(s in REMOTE for s in (stages[:1] if mode == "guided" else stages))


def submit(service, documents, target, key: SecretStr):
    # Older clients may still request CQ, but never an implicit export.
    require(target in ("cq", "validation"), "unsupported plan")
    return start(
        service,
        documents,
        target,
        "module" if target == "cq" else "full",
        uuid4().hex,
        key,
    )


def start(service, documents, target, mode, operation, key):
    require(
        (mode == "module" and target in ("terms", "cq"))
        or (mode in ("guided", "full") and target == "validation"),
        "unsupported plan",
    )
    request = Request(
        schema_version="1.0",
        documents=tuple(sorted(documents, key=lambda d: d.document_sha256)),
        target=target,
        config_digest=digest(service, mode, operation),
    )
    request = Request.model_validate_json(request.model_dump_json())
    with service.lock:
        materials = read_release(service.jobs.ledger, request)
        build_id = identity(request, materials)
        for existing in service.jobs.list_status():
            if existing.operation == operation:
                require(existing.build_id == build_id, "duplicate plan")
                return existing
            if (
                existing.mode == mode
                and existing.request.target == target
                and existing.request.documents == request.documents
                and existing.status in ("queued", "running", "waiting")
                and compatible(service, existing)
            ):
                raise PermissionError("duplicate plan")
        handlers = prepare(service, request, materials, key, build_id)
        state = service.jobs.submit(
            request, mode=mode, operation=operation, expected_id=build_id
        )
        service.pool.submit(service.jobs.run, build_id, handlers)
        return state


def advance(service, build_id, attempt, get_key):
    with service.lock:
        jobs = service.jobs
        state = jobs.status(build_id)
        require(
            state.mode
            and state.attempt == attempt
            and state.status in ("waiting", "failed"),
            "not resumable",
        )
        require(compatible(service, state), "configuration changed")
        materials = jobs.materials(build_id)
        remaining = state.request.stages[len(state.completed) :]
        key = None
        if needs_consent(state.mode, remaining):
            require(
                sum(c["count"] for c in service.calls(build_id)) < 12,
                "call budget exceeded",
            )
            key = get_key()
        handlers = prepare(service, state.request, materials, key, build_id)
        queued = jobs.transition_plan(build_id, attempt)
        service.pool.submit(jobs.run, build_id, handlers)
        return queued


def prepare(service, request, materials, key, build_id):
    jobs = service.jobs
    if request.target == "terms":
        return {"terms": service.handlers["terms"]}
    target, documents = request.target, request.documents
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
            and ctx.build_id == build_id
            and ctx.stage in ("cq", "tbox", "abox")
            and 0 < len(prompt) <= 16000
        )

    def record(key, model):
        current = jobs.status(key)
        require(
            key == build_id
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
        models = (MODEL,)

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

    handlers = {"terms": service.handlers["terms"], "validation": validate}
    # Local steps never obtain credentials or install any remote handler.
    if key is None:
        return handlers
    client = DeepSeek(api_key=key)
    options = {
        "model": MODEL,
        "client": client,
        "authorize": authorize,
        "record_call": record,
    }
    handlers.update(
        cq=Questions(client, scope, service.root / "drafts"),
        tbox=tbox.make_handler(jobs.ledger, **options),
        abox=abox.make_handler(jobs.ledger, source_ids=sources, **options),
    )
    return handlers
