"""Private local ontology endpoints."""

from typing import Literal

import samod_preview

from deepseek_build import advance, compatible, needs_consent, start
from deepseek_config import configured, credential
from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from src.common.schemas import Digest
from src.ontology.builds import Mode
from src.ontology.contracts import STAGES, Revision, Stage
from src.ontology.integration import Workbench

router = APIRouter(prefix="/api/v1/ontology", tags=["本体构建"])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class OntologyRevision(Revision):
    pass


class BuildInput(Input):
    target: Stage
    documents: list[OntologyRevision] = Field(min_length=1, max_length=100)


class PlanInput(Input):
    mode: Mode
    target: Literal["validation", "terms", "cq"]
    operation: str = Field(pattern=r"^[0-9a-f]{32}$")
    documents: list[OntologyRevision] = Field(min_length=1, max_length=100)


class SearchInput(Input):
    query: str = Field(min_length=1, max_length=100, pattern=r"\S")


class Retry(Input):
    attempt: int = Field(ge=0)


def checked(fn, *args):
    try:
        return fn(*args)
    except ModuleNotFoundError:
        raise HTTPException(503, "处理器或依赖未安装") from None
    except (
        PermissionError,
        ValueError,
        OSError,
        KeyError,
        IndexError,
        TypeError,
        SyntaxError,
    ) as exc:
        reason = {
            "incomplete export": "验证或导出尚未完成",
            "unaccepted": "该构建尚未通过业务验收",
            "inactive or unreviewed result": "非当前结果或尚未审核，请前往解析审核",
            "stale or unapproved revision": "审核未通过或版本已过期，请刷新后核对门禁",
            "no release for requested use": "所选文档缺少目标用途放行",
            "terms not released": "术语用途未放行",
            "cq not released": "CQ 用途未放行",
            "no joint RAG/CQ release": "当前文档没有 RAG 与 CQ 双放行单元",
            "no joint release": "无 RAG 与 CQ 同时放行的单元",
            "configuration changed": "处理器或许可已变更，请重新提交新版本",
            "duplicate plan": "相同构建正在执行或等待确认，请在构建记录中查看。",
            "unsupported plan": "完整和分阶段构建止于验证，独立模块仅支持术语提取或 CQ 提炼。",
            "call budget exceeded": "本次构建已用完 12 次调用额度，不能继续外发。",
            "release changed": "放行范围已改变，请刷新并重新核对文档。",
            "not resumable": "任务状态已变化，请刷新",
            "archive changed": "原件或结果归档校验失败",
            "invalid waiver": "人工豁免记录无效或已过期，请刷新后重新核验",
            "waiver release mismatch": "人工豁免放行单元已变化，请刷新审核页重新确认",
        }.get(str(exc), "当前版本、放行或文件校验失败，请刷新并核查审核记录")
        raise HTTPException(409, reason) from None


@router.get("/builds")
def builds(request: Request):
    service: Workbench = request.app.state.ontology
    return {
        "deepseek_ready": configured(),
        "experiment": samod_preview.summary(service),
        "handlers": list(service.handlers),
        "external": service.policy is not None,
        "retrieval": service.modules["terms"] is not None,
        "builds": [
            dict(
                **s.model_dump(mode="json"),
                calls=service.calls(s.build_id),
                compatible=compatible(service, s),
            )
            for s in service.jobs.list_status()
        ],
    }


@router.post("/builds", status_code=202)
def submit_build(request: Request, body: BuildInput):
    return checked(request.app.state.ontology.submit, body.documents, body.target)


@router.post("/builds/{key}/resume", status_code=202)
def retry_build(request: Request, key: Digest, body: Retry):
    checked(request.app.state.ontology.resume, key, body.attempt)
    return {"build_id": key}


def projection(service, key, revisions):
    """Allow a whole build or one exact revision within it, never a loose ID."""
    if not revisions:
        return None  # Existing build-key clients request the complete build.
    docs = service.jobs.status(key).request.documents
    tokens = {
        f"{r.document_sha256}:{r.result_sha256}:{r.version}": r for r in docs
    }
    if len(revisions) == len(tokens) and set(revisions) == tokens.keys():
        return None
    if len(revisions) == 1 and revisions[0] in tokens:
        return tokens[revisions[0]]
    raise HTTPException(409, "所选文档或版本与构建不匹配，请刷新版本")


def document_report(result, revision):
    # Keep only facts whose entire citation set resolves to the chosen release.
    # Validation, query answers, diagnostics and exports describe the whole build.
    materials = [
        m for m in result["materials"]
        if m.release.document_sha256 == revision.document_sha256
        and m.release.result_sha256 == revision.result_sha256
        and m.release.version == revision.version
    ]
    refs = {m.unit_id: m.citation.model_dump(mode="json") for m in materials}

    def local(row):
        return bool(row["evidence"]) and all(
            refs.get(c["unit_id"]) == c for c in row["evidence"]
        )

    outputs = []
    for output in result["outputs"]:
        stage = output["stage"]
        if stage in ("terms", "cq", "tbox", "abox"):
            rows = [row for row in output["items"] if local(row)]
            outputs.append({"stage": stage, "items": rows})
    ids = {row["id"] for o in outputs for row in o["items"]}
    for output in outputs:
        if output["stage"] == "cq":
            output["items"] = [
                dict(row, term_ids=[t for t in row["term_ids"] if t in ids])
                for row in output["items"]
            ]
        if output["stage"] == "tbox":
            output["items"] = [
                row for row in output["items"]
                if row["predicate"] not in ("o4:coversCQ", "o4:sourceTerm")
                or row["object"] in ids
            ]
    return {
        "outputs": outputs,
        "materials": materials,
        "reports": {"validation": "unverified", "queries_executed": 0},
        "projected": True,
    }


@router.get("/builds/{key}/report")
def report(request: Request, key: Digest, revision: list[str] = Query(default=[])):
    service = request.app.state.ontology
    if key == samod_preview.KEY:
        return checked(samod_preview.snapshot, service, revision)["report"]
    selected = checked(projection, service, key, revision)
    result = checked(service.report, key)
    if selected is not None:
        return checked(document_report, result, selected)
    path = service.root / "exports" / key / "queries.json"
    if path.is_file():
        import json

        from pyoxigraph import RdfFormat, parse

        blobs = checked(
            service.modules["export"].verify_export,
            service.jobs,
            service.root / "exports",
            key,
        )
        result["reports"]["triples"] = len(
            set(parse(blobs["ontology.ttl"], format=RdfFormat.TURTLE))
        )
        result["reports"]["queries"] = json.loads(path.read_bytes())
    return result


@router.post("/builds/{key}/search")
def search(
    request: Request, key: Digest, body: SearchInput,
    revision: list[str] = Query(default=[]),
):
    service = request.app.state.ontology
    selected = checked(projection, service, key, revision)
    return checked(service.search, key, body.query.strip(), selected)


@router.get("/builds/{key}/files/{name}")
def download(request: Request, key: Digest, name: str):
    if name not in ("ontology.owl", "ontology.ttl", "ontology.jsonld"):
        raise HTTPException(404, "无此导出文件")
    if key == samod_preview.KEY:
        data = checked(samod_preview.download, request.app.state.ontology, name)
    else:
        data = checked(request.app.state.ontology.download, key, name)
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{key[:12]}-{name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/deepseek", status_code=202)
def deepseek(request: Request, body: BuildInput):
    from deepseek_build import submit

    local_request(request)
    return checked(
        submit,
        request.app.state.ontology,
        body.documents,
        body.target,
        consent(request),
    )


def local_request(request):
    host = request.headers.get("host")
    if (
        host not in ("127.0.0.1:8546", "localhost:8546")
        or request.headers.get("origin") != "http://" + host
        or request.headers.get("content-type") != "application/json"
    ):
        raise HTTPException(403, "请从本机工作台单次授权")
    if request.query_params or "x-deepseek-key" in request.headers:
        raise HTTPException(400, "请刷新工作台，使用服务端配置")


def consent(request):
    if request.headers.get("x-authorize") != "deepseek-v4-pro-once":
        raise HTTPException(403, "请从本机工作台单次授权")
    key = credential()
    if key is None:
        raise HTTPException(503, "服务端 DeepSeek 配置不可用，请检查启动账户和加密配置")
    return key


@router.post("/plans", status_code=202)
def plan(request: Request, body: PlanInput):
    local_request(request)
    stages = (
        STAGES[: STAGES.index("validation") + 1]
        if body.target == "validation"
        else (body.target,)
    )
    key = consent(request) if needs_consent(body.mode, stages) else None
    return checked(
        start,
        request.app.state.ontology,
        body.documents,
        body.target,
        body.mode,
        body.operation,
        key,
    )


@router.post("/plans/{key}/continue", status_code=202)
def confirm(request: Request, key: Digest, body: Retry):
    local_request(request)
    return checked(
        advance, request.app.state.ontology, key, body.attempt, lambda: consent(request)
    )
