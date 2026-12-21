"""Single-use, host-only extraction. No web route, saved credentials or auto-resume."""

import json
from pathlib import Path

from src.common import llm_client

from .. import abox, cq, tbox
from ..contracts import Request, Revision
from ..release import fingerprint, read_release, require
from ..terms.rag import CQIndex
from . import Policy, Workbench


def released(ledger: Path, revision: Revision):
    """Only current, approved, purpose-checked O1 inputs may enter scope selection."""
    return read_release(
        ledger,
        Request(
            schema_version="1.0",
            documents=(revision,),
            target="export",
            config_digest=fingerprint("preflight"),
        ),
    )


def check_scope(rows, scope, source_ids):
    allowed = {
        m.citation: m
        for m in rows
        if {"rag", "cq"} <= set(m.purposes)
        and m.unit.role in {"body", "clause", "term"}
        and not any(s.image_source for s in m.unit.sources)
    }
    require(
        any(scope.topic in m.unit.text for m in allowed.values()), "unreleased topic"
    )
    for part in scope.cleared:
        require(
            part.citation in allowed
            and part.text in allowed[part.citation].unit.text
            and part.text in allowed[part.citation].unit.source_text,
            "unreleased excerpt",
        )
    require(
        source_ids
        and source_ids
        <= {
            m.unit_id
            for m in rows
            if "cq" in m.purposes
            and m.unit.role in {"term", "body", "clause"}
            and m.unit.source_text.strip()
            and not any(source.image_source for source in m.unit.sources)
        },
        "invalid instance scope",
    )


def matches_prompt(jobs, ctx, prompt, scope, source_ids):
    if jobs.results(ctx.build_id) != ctx.previous:
        return False
    if ctx.stage == "cq":
        parts = cq.select(ctx, scope, CQIndex(jobs, ctx))
        data = {"topic": scope.topic, "excerpts": [p.text for p in parts]}
        return prompt == cq.PROMPT + "\n" + json.dumps(data, ensure_ascii=False)
    if ctx.stage == "tbox":
        return prompt == tbox._inputs(ctx)[2]
    if ctx.stage == "abox":
        vocab = abox._inputs(ctx)
        return any(
            prompt == abox.batch_prompt(vocab, batch)
            for batch in abox._batches(
                m for m in ctx.materials if m.unit_id in source_ids
            )
        )
    return False


def grant_active(grant: Path, key: str | None):
    try:
        return (
            key is not None
            and llm_client.BASE_URL == "https://api.aisj.ai/v1"
            and grant.read_text(encoding="ascii") == key
            and grant.with_suffix(".consumed").read_text(encoding="ascii") == key
        )
    except (OSError, UnicodeError):
        return False


def extract_once(
    root: Path,
    ledger: Path,
    revision: Revision,
    scope: cq.Scope,
    source_ids: frozenset[str],
    *,
    grant: Path,
    client_factory,
):
    """A private, exclusive grant path must be new for this invocation.

    Remove the active marker to revoke. Its consumed sibling is retained even on
    failure. The live ledger is always read-only and the new build DB is local.
    """
    rows = released(ledger, revision)
    scope = cq.Scope.model_validate_json(scope.model_dump_json())
    source_ids = frozenset(source_ids)
    check_scope(rows, scope, source_ids)
    require(llm_client.BASE_URL == "https://api.aisj.ai/v1", "unexpected endpoint")
    require(grant.suffix == ".active" and not grant.exists(), "invalid grant path")
    require(not grant.with_suffix(".consumed").exists(), "spent grant")
    root.mkdir(parents=True, exist_ok=False)
    active = None

    def current():
        return grant_active(grant, active)

    def permit(ctx, prompt):
        return (
            ctx.build_id == active
            and current()
            and ctx.request.documents == (revision,)
            and ctx.request.target == "export"
            and matches_prompt(service.jobs, ctx, prompt, scope, source_ids)
        )

    client = client_factory()
    require(type(client) is llm_client.LLMClient, "expected O0 client")
    batches = list(abox._batches(m for m in rows if m.unit_id in source_ids))
    policy = Policy(
        "single-v1", scope, permit, 3 + len(batches), client, source_ids, current
    )
    service = Workbench(root, ledger, policy=policy)
    try:
        request = Request(
            schema_version="1.0",
            documents=(revision,),
            target="export",
            config_digest=service.digest,
        )
        state = service.jobs.submit(request)
        active = state.build_id
        require(service.jobs.materials(active) == rows, "release changed")
        with grant.with_suffix(".consumed").open("x", encoding="ascii") as handle:
            handle.write(active)
        with grant.open("x", encoding="ascii") as handle:
            handle.write(active)
        handlers = {
            stage: service.handlers[stage] for stage in ("terms", "cq", "tbox", "abox")
        }
        state = service.jobs.run(active, handlers)
        return state, service.calls(active)
    finally:
        try:
            if current():
                grant.unlink(missing_ok=True)
        finally:
            active = None
            service.close()
