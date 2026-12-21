"""Single local workbench scheduler. All processor inputs come from O1."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.common.llm_client import LLMClient

from ..builds import Builds
from ..contracts import STAGES, Context, Request
from ..release import fingerprint, read_release, require


@dataclass(frozen=True)
class Policy:
    # Trusted host only. Never accept prompts, scope, or permits from HTTP.
    revision: str
    scope: object  # O3 Scope
    permit: Callable[[Context, str], bool]
    max_calls: int
    client: LLMClient | None = None


class MeteredClient:
    """O3 changes models on fallback. Check the actual prompt on each attempt."""

    def __init__(self, service, context, model=None):
        self.service, self.context, self.model = service, context, model

    def model_copy(self, *, update):
        return MeteredClient(self.service, self.context, update["model"])

    def generate(self, prompt, schema):
        from src.common.llm_client import LLMClient

        require(
            self.service.authorize(self.context, prompt), "external permission denied"
        )
        client = self.service.policy.client
        client = (
            client.model_copy(update={"model": self.model, "retries": 0})
            if client is not None
            else LLMClient.from_env(model=self.model, retries=0)
        )
        self.service.record(self.context.build_id, self.model)
        return client.generate(prompt, schema)


def processor(stage):
    try:
        return import_module("src.ontology." + stage)
    except ModuleNotFoundError:
        return None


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
            "model": "gpt-6.3-astra",
            "effort": "medium",
            "policy": None
            if policy is None
            else [
                policy.revision,
                policy.scope.model_dump(mode="json"),
                policy.max_calls,
                policy.client.model_dump(mode="json", include={"timeout", "max_tokens"})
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
        self.jobs = Builds(root / "builds.sqlite", ledger)
        self.accept = accept
        self.queries = queries
        self.digest = config(
            policy,
            [
                revision,
                str(root.resolve()),
                [q.model_dump(mode="json") for q in queries],
            ],
        )
        self.modules = {s: processor(s) for s in STAGES}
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
            if state.status == "queued" and state.request.config_digest == self.digest:
                self.schedule(state.build_id)

    def close(self):
        self.pool.shutdown(wait=True)
        self.lease.close()

    def assemble(self):
        handlers = {}
        if module := self.modules["terms"]:
            handlers["terms"] = module.handle
        if self.policy:
            options = {"authorize": self.authorize, "record_call": self.record}
            # The integrated O3/O4/O5 API (1b3e111) supports injected O0 clients.
            updated = hasattr(self.modules["cq"], "make_handler")
            if updated:
                options["client"] = self.policy.client
            if self.modules["cq"] and self.modules["terms"]:
                if updated:
                    from ..terms.rag import CQIndex

                    handlers["cq"] = self.modules["cq"].make_handler(
                        self.jobs,
                        scope=self.policy.scope,
                        directory=self.root / "drafts",
                        retriever_factory=CQIndex,
                        **options,
                    )
                else:
                    handlers["cq"] = self.questions
            for stage in ("tbox", "abox"):
                if module := self.modules[stage]:
                    handlers[stage] = module.make_handler(
                        self.jobs.ledger,
                        **options,
                    )
        if module := self.modules["validation"]:
            handlers["validation"] = module.make_handler(self.jobs.ledger, self.queries)
        if module := self.modules["export"]:
            handlers["export"] = module.make_handler(self.jobs, self.root / "exports")
        return handlers

    def authorize(self, ctx, prompt):
        self.jobs.materials(ctx.build_id)
        return self.policy is not None and self.policy.permit(ctx, prompt) is True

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
        self.jobs.materials(key)
        state = self.jobs.status(key)
        require(
            self.policy
            and state.status == "running"
            and state.request.config_digest == self.digest,
            "no permission",
        )
        with closing(sqlite3.connect(self.jobs.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            n = db.execute(
                "SELECT count(*) FROM calls WHERE build_id=?", (key,)
            ).fetchone()[0]
            require(n < self.policy.max_calls, "call budget exceeded")
            db.execute(
                "INSERT INTO calls(build_id,stage,model) VALUES(?,?,?)",
                (key, state.stage, model),
            )

    def questions(self, ctx, progress):
        from ..terms.rag import CQIndex

        return self.modules["cq"].CQHandler(
            MeteredClient(self, ctx),
            self.policy.scope,
            self.root / "drafts",
            retriever=CQIndex(self.jobs, ctx),
        )(ctx, progress)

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
                state.attempt == attempt
                and state.status in ("waiting", "failed")
                and key not in self.active,
                "not resumable",
            )
            require(state.request.config_digest == self.digest, "configuration changed")
            self.jobs.materials(key)
            self.schedule(key)

    def search(self, key, query):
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
        index = CQIndex(self.jobs, ctx)
        hits = [
            {"text": h.chunk.text, "score": h.score, "evidence": ctx.check_hit(h.chunk)}
            for h in index.retrieve(query)
        ]
        self.jobs.results(key)
        return {"chunks": index.chunk_count, "hits": hits}

    def report(self, key):
        outputs = self.jobs.results(key)
        materials = self.jobs.materials(key)
        reports = {}
        for output in outputs:
            if output.stage == "terms" and self.modules["terms"]:
                from ..terms.inventory import inventory

                reports["terms"] = inventory(self.jobs, key)
            if output.stage == "cq" and self.modules["cq"]:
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
                    audit = getattr(self.modules["validation"], "audit_questions", None)
                    if request.target == "cq" and audit:
                        anchors = {
                            q.id: reports["cq"][q.id][0].anchor for q in output.items
                        }
                        reports["diagnostic"] = audit(
                            self.jobs.ledger, request, output, anchors
                        )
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
            tuple(o.stage for o in outputs) == STAGES and outputs[-2].passed,
            "incomplete export",
        )
        require(
            self.accept is not None and self.accept(key, outputs) is True, "unaccepted"
        )
        module = self.modules["export"]
        require(module is not None, "missing exporter")
        blobs = module.verify_export(self.jobs, self.root / "exports", key)
        require(outputs == self.jobs.results(key), "changed build")
        return blobs

    def download(self, key, name):
        return self.verified(key)[name]
