"""Offline query planning after generation, bound to a single committed graph."""

from pydantic import model_validator

from .. import export, validation
from ..contracts import STAGES, Record, Text
from ..release import fingerprint, require
from ..validation import Query
from ..validation.graph import CLASS, COVER, DATA, DEF, OBJ, TYPE


class Decision(Record):
    cq_id: Text
    query: Query | None
    reason: Text

    @model_validator(mode="after")
    def match(self):
        if self.query is not None and self.cq_id != self.query.cq_id:
            raise ValueError("query target mismatch")
        return self


class Plan(Record):
    build_id: Text
    graph_digest: Text
    decisions: tuple[Decision, ...]


def worksheet(jobs, key):
    outputs = jobs.results(key)
    questions = next((o.items for o in outputs if o.stage == "cq"), ())
    graph = outputs[:4]
    complete = tuple(o.stage for o in graph) == STAGES[:4]
    tbox = graph[2].items if complete else ()
    kinds = {r.subject: r.object for r in tbox if r.predicate == TYPE}
    rows = []
    for q in questions:
        candidates = []
        for r in tbox:
            if r.predicate != COVER or r.object != q.id:
                continue
            kind = kinds.get(r.subject)
            if kind == CLASS:
                candidates.extend(
                    [
                        Query(cq_id=q.id, predicate=DEF, subject=r.subject),
                        Query(cq_id=q.id, predicate=TYPE, object=r.subject),
                    ]
                )
            elif kind in (OBJ, DATA):
                candidates.append(Query(cq_id=q.id, predicate=r.subject))
        rows.append(
            {
                "cq_id": q.id,
                "question": q.question,
                "units": [ref.unit_id for ref in q.evidence],
                "candidates": [p.model_dump(mode="json") for p in candidates],
            }
        )
    return {
        "build_id": key,
        "graph_digest": fingerprint([o.model_dump(mode="json") for o in graph])
        if complete
        else None,
        "questions": rows,
    }


def check_decisions(sheet, decisions):
    ids = {row["cq_id"] for row in sheet["questions"]}
    require(
        ids and len(ids) == len(decisions) and ids == {d.cq_id for d in decisions},
        "incomplete CQ decisions",
    )
    return tuple(d.query for d in decisions if d.query is not None)


def finish(jobs, plan: Plan):
    """No credentials, model handlers or business acceptance are involved."""
    root = jobs.path.parent
    plan = Plan.model_validate_json(plan.model_dump_json())
    key = plan.build_id
    sheet = worksheet(jobs, key)
    require(sheet["graph_digest"] == plan.graph_digest, "unverified graph")
    queries = check_decisions(sheet, plan.decisions)
    require(jobs.status(key).completed == STAGES[:4], "not awaiting validation")
    # Freeze the reviewed choices before O6. An interrupted attempt may only replay them.
    path = root / "plans" / (key + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as f:
            f.write(plan.model_dump_json())
    except FileExistsError:
        require(
            Plan.model_validate_json(path.read_bytes()) == plan, "changed CQ decisions"
        )
    validate = validation.make_handler(jobs.ledger, queries)

    def checked(ctx, progress):
        require(
            ctx.build_id == key and jobs.results(key) == ctx.previous, "changed graph"
        )
        require(
            fingerprint([o.model_dump(mode="json") for o in ctx.previous])
            == plan.graph_digest,
            "changed graph",
        )
        return validate(ctx, progress)

    state = jobs.run(
        key,
        {
            "validation": checked,
            "export": export.make_handler(jobs, root / "exports"),
        },
    )
    if state.status == "succeeded":
        export.verify_export(jobs, root / "exports", key)
    return state
