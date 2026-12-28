"""Single local workbench scheduler. All processor inputs come from O1."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from threading import RLock, local

from src.common.llm_client import MODELS, LLMClient

from ..builds import Builds
from ..contracts import STAGES, Context, Request, validation_status
from ..cq import Scope
from ..release import fingerprint, read_release, require


@dataclass(frozen=True)
class Policy:
    # Trusted host only. Never accept prompts, scope, or permits from HTTP.
    revision: str
    scope: Scope
    permit: Callable[[Context, str], bool]
    max_calls: int
    client: LLMClient | None = None
    instance_sources: frozenset[str] | None = None
    active: Callable[[], bool] | None = None

    def __post_init__(self):
        if not self.revision.strip() or not callable(self.permit):
            raise ValueError("missing policy revision or permit")
        if type(self.max_calls) is not int or self.max_calls < 0:
            raise ValueError("invalid call budget")
        if not isinstance(self.scope, Scope):
            raise TypeError("expected O3 Scope")
        object.__setattr__(
            self, "scope", Scope.model_validate_json(self.scope.model_dump_json())
        )
        if self.client is not None and not isinstance(self.client, LLMClient):
            raise TypeError("expected O0 client")
        if self.instance_sources is not None and not isinstance(
            self.instance_sources, frozenset
        ):
            raise TypeError("expected frozen O5 source IDs")


def acceptance_digest(key, outputs):
    """Bind a business decision to the exact six committed outputs and build."""
    require(
        tuple(o.stage for o in outputs) == STAGES
        and validation_status(outputs) == "passed",
        "incomplete export",
    )
    return fingerprint([key, [o.model_dump(mode="json") for o in outputs]])


def workbench_factory(
    *,
    revision: str,
    policy: Policy | None = None,
    queries=(),
    accepted_digest: Callable[[str], str | None] | None = None,
):
    """Trusted lifespan hook. Read the current acceptance record on each download."""
    if not revision.strip() or (policy is not None and not isinstance(policy, Policy)):
        raise ValueError("invalid workbench configuration")
    if accepted_digest is not None and not callable(accepted_digest):
        raise TypeError("expected acceptance lookup")

    def accept(key, outputs):
        return accepted_digest is not None and accepted_digest(
            key
        ) == acceptance_digest(key, outputs)

    return partial(
        Workbench,
        revision=revision,
        policy=policy,
        queries=tuple(queries),
        accept=accept if accepted_digest is not None else None,
    )


def config(policy, revision):
    root = Path(__file__).resolve().parents[2]
    sources = {}
    for directory in ("ontology", "common", "step1_ingest/path_b_rag"):
        for file in (root / directory).rglob("*.py"):
            sources[file.relative_to(root).as_posix()] = sha256(
                file.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
    try:
        oxigraph = version("pyoxigraph")
    except PackageNotFoundError:
        oxigraph = None
    return fingerprint(
        {
            "sources": sources,
            "oxigraph": oxigraph,
            "revision": revision,
            "index": "bm25",
            "models": MODELS,
            "effort": "medium",
            "policy": None
            if policy is None
            else [
                policy.revision,
                policy.scope.model_dump(mode="json"),
                policy.max_calls,
                policy.active is not None,
                sorted(policy.instance_sources)
                if policy.instance_sources is not None
                else None,
                policy.client.model_dump(
                    mode="json", include={"timeout", "max_tokens", "model"}
                )
                if policy.client is not None
                else None,
            ],
        }
    )


class Workbench:
    def __init__(
        self,
        root: Path,
        ledger: Path,
        *,
        policy: Policy | None = None,
        plugins=None,
        accept=None,
        queries=(),
        revision="local-v1",
    ):
        root.mkdir(parents=True, exist_ok=True)
        self.root, self.policy = root, policy
        self.pending_call = local()
        self.jobs = Builds(root / "builds.sqlite", ledger)
        if accept is not None and not callable(accept):
            raise TypeError("expected acceptance callback")
        self.accept = accept
        self.queries = tuple(queries)
        self.digest = config(
            policy,
            [
                revision,
                str(root.resolve()),
                [q.model_dump(mode="json") for q in self.queries],
            ],
        )
        self.modules = {s: import_module("src.ontology." + s) for s in STAGES}
        self.handlers = self.assemble()
        if plugins:
            self.handlers.update(plugins(self))
        self.lock, self.active = RLock(), set()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ontology")
        with closing(sqlite3.connect(self.jobs.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls(build_id TEXT, stage TEXT, model TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP)"
            )
        # A separate SQLite writer lock excludes another live scheduler during recovery.
        self.lease = sqlite3.connect(
            root / "worker.sqlite", timeout=0, check_same_thread=False
        )
        try:
            self.lease.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            self.close()
            raise
        for state in reversed(self.jobs.list_status()):
            if state.status == "running":
                state = self.jobs.recover(state.build_id, state.attempt)
            if state.mode and state.status == "queued":
                # Restart never restores consent, even between automatic stages.
                self.jobs.transition_plan(
                    state.build_id, state.attempt, interrupted=True
                )
                continue
            if state.status == "queued" and state.request.config_digest == self.digest:
                self.schedule(state.build_id)

    def close(self):
        self.pool.shutdown(wait=True)
        self.lease.close()

    def assemble(self):
        handlers = {"terms": self.modules["terms"].handle}
        if self.policy:
            from ..terms.rag import CQIndex

            options = {
                "authorize": self.authorize,
                "record_call": self.record,
                "client": self.policy.client,
            }
            handlers["cq"] = self.modules["cq"].make_handler(
                self.jobs,
                scope=self.policy.scope,
                directory=self.root / "drafts",
                retriever_factory=CQIndex,
                **options,
            )
            for stage in ("tbox", "abox"):
                if stage == "abox":
                    options["source_ids"] = self.policy.instance_sources
                    if self.policy.instance_sources is not None:
                        options["excerpts"] = self.policy.scope.cleared
                handlers[stage] = self.modules[stage].make_handler(
                    self.jobs.ledger,
                    model=self.policy.client.model if self.policy.client else MODELS[0],
                    **options,
                )
        handlers["validation"] = self.modules["validation"].make_handler(
            self.jobs.ledger, self.queries
        )
        handlers["export"] = self.modules["export"].make_handler(
            self.jobs, self.root / "exports"
        )
        return handlers

    def authorize(self, ctx, prompt):
        self.pending_call.ticket = None
        self.jobs.materials(ctx.build_id)
        state = self.jobs.status(ctx.build_id)
        allowed = (
            self.policy is not None
            and state.status == "running"
            and state.stage == ctx.stage
            and ctx.stage in ("cq", "tbox", "abox")
            and state.request == ctx.request
            and state.request.config_digest == self.digest
            and self.policy.permit(ctx, prompt) is True
            and self.policy.client is not None
            and self.policy.max_calls > 0
        )
        if allowed:
            self.pending_call.ticket = (ctx.build_id, ctx.stage, state.attempt)
        return allowed

    def calls(self, key):
        with closing(sqlite3.connect(self.jobs.path)) as db:
            return [
                {"stage": s, "model": m, "count": n}
                for s, m, n in db.execute(
                    "SELECT stage,model,count(*) FROM calls WHERE build_id=? GROUP BY stage,model",
                    (key,),
                )
            ]

    def record(self, key, model):
        ticket = getattr(self.pending_call, "ticket", None)
        self.pending_call.ticket = None
        self.jobs.materials(key)
        with closing(sqlite3.connect(self.jobs.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = self.jobs.status(key)
            require(
                self.policy
                and state.status == "running"
                and state.request.config_digest == self.digest
                and ticket == (key, state.stage, state.attempt)
                and (self.policy.active is None or self.policy.active() is True)
                and model in MODELS
                and (state.stage == "cq" or model == self.policy.client.model),
                "no permission",
            )
            n = db.execute(
                "SELECT count(*) FROM calls WHERE build_id=?", (key,)
            ).fetchone()[0]
            require(n < self.policy.max_calls, "call budget exceeded")
            db.execute(
                "INSERT INTO calls(build_id,stage,model) VALUES(?,?,?)",
                (key, state.stage, model),
            )

    def submit(self, documents, target):
        request = Request(
            schema_version="1.0",
            documents=tuple(documents),
            target=target,
            config_digest=self.digest,
        )
        if "cq" in request.stages:
            materials = read_release(self.jobs.ledger, request)
            joint = {
                m.release.document_sha256
                for m in materials
                if "rag" in m.purposes and "cq" in m.purposes
            }
            terms = {
                m.release.document_sha256
                for m in materials
                if "terms" in request.stages and "terms" in m.purposes
            }
            require(
                joint
                and all(d.document_sha256 in joint | terms for d in request.documents),
                "no joint release",
            )
        state = self.jobs.submit(request)
        if state.status == "queued":
            self.schedule(state.build_id)
        return state

    def schedule(self, key):
        with self.lock:
            if key not in self.active:
                self.active.add(key)
                self.pool.submit(self.run, key)

    def run(self, key):
        try:
            self.jobs.run(key, self.handlers)
        finally:
            with self.lock:
                self.active.discard(key)

    def resume(self, key, attempt):
        with self.lock:
            state = self.jobs.status(key)
            require(
                state.mode is None
                and state.attempt == attempt
                and state.status in ("waiting", "failed")
                and key not in self.active,
                "not resumable",
            )
            require(state.request.config_digest == self.digest, "configuration changed")
            self.jobs.materials(key)
            self.schedule(key)

    def search(self, key, query, revision=None):
        from ..terms.rag import CQIndex

        request = self.jobs.status(key).request
        ctx = Context(
            schema_version="1.0",
            stage="cq",
            request=request,
            build_id=key,
            previous=(),
            materials=tuple(m for m in self.jobs.materials(key) if "cq" in m.purposes),
        )
        index = CQIndex(self.jobs, ctx, revision=revision)
        hits = [
            {
                "text": h.chunk.text,
                "embed_text": h.chunk.embed_text,
                "document_title": h.chunk.document_title,
                "section_titles": h.chunk.section_titles,
                "low_weight": h.chunk.low_weight,
                "score": h.score,
                "evidence": ctx.check_hit(h.chunk),
            }
            for h in index.retrieve(query)
        ]
        self.jobs.results(key)
        return {"chunks": index.chunk_count, "hits": hits}

    def report(self, key):
        outputs = self.jobs.results(key)
        materials = self.jobs.materials(key)
        reports = {
            "validation": validation_status(outputs),
            "queries_executed": next(
                (len(o.executed) for o in outputs if o.stage == "validation"), 0
            ),
        }
        for output in outputs:
            if output.stage == "terms":
                from ..terms.inventory import inventory

                reports["terms"] = inventory(self.jobs, key)
            if output.stage == "cq":
                path = self.root / "drafts" / key / "cq.json"
                if path.is_file():
                    draft = self.modules["cq"].Draft.model_validate_json(
                        path.read_bytes()
                    )
                    require(
                        set(draft.details) == {q.id for q in output.items},
                        "wrong draft",
                    )
                    allowed = {
                        m.citation: m.unit.text
                        for m in materials
                        if "cq" in m.purposes and "rag" in m.purposes
                    }
                    for q in output.items:
                        for i in draft.details[q.id]:
                            require(
                                0 <= i < len(draft.response.questions),
                                "invalid question",
                            )
                            candidate = draft.response.questions[i]
                            require(
                                0 <= candidate.source < len(draft.sources),
                                "invalid source",
                            )
                            citation = draft.sources[candidate.source]
                            require(
                                citation in q.evidence
                                and candidate.anchor in allowed[citation]
                                and candidate.anchor in candidate.question
                                and self.modules["cq"].normalize(candidate.question)
                                == self.modules["cq"].normalize(q.question),
                                "invalid CQ report",
                            )
                    reports["cq"] = {
                        q.id: [draft.response.questions[i] for i in draft.details[q.id]]
                        for q in output.items
                    }
                    reports["draft_calls"] = draft.calls
                    request = self.jobs.status(key).request
                    if request.target == "cq":
                        anchors = {
                            q.id: reports["cq"][q.id][0].anchor for q in output.items
                        }
                        reports["diagnostic"] = self.modules[
                            "validation"
                        ].audit_questions(self.jobs.ledger, request, output, anchors)
        if any(o.stage == "export" for o in outputs):
            try:
                self.verified(key)
            except PermissionError as exc:
                reports["blocked"] = (
                    "该构建尚未通过业务验收"
                    if str(exc) == "unaccepted"
                    else "导出许可或当前版本校验失败"
                )
            except (ValueError, OSError, SyntaxError):
                reports["blocked"] = "导出文件缺失、损坏或与已提交图不一致"
        require(outputs == self.jobs.results(key), "changed build")
        return {
            "outputs": [
                o.model_dump(mode="json", exclude={"items": {"__all__": {"uri"}}})
                for o in outputs
            ],
            "reports": reports,
            "materials": materials,
        }

    def verified(self, key):
        outputs = self.jobs.results(key)
        require(
            tuple(o.stage for o in outputs) == STAGES
            and validation_status(outputs) == "passed",
            "incomplete export",
        )
        try:
            accepted = self.accept is not None and self.accept(key, outputs) is True
        except Exception:  # noqa: BLE001 - host lookup failures must deny publication
            raise PermissionError("unaccepted") from None
        require(accepted, "unaccepted")
        module = self.modules["export"]
        blobs = module.verify_export(self.jobs, self.root / "exports", key)
        require(outputs == self.jobs.results(key), "changed build")
        return blobs

    def download(self, key, name):
        return self.verified(key)[name]
