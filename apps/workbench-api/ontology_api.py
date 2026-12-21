"""Private local O8 endpoints. No external permission controls over HTTP."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from src.common.schemas import Digest
from src.ontology.contracts import Revision, Stage
from src.ontology.integration import Workbench

router = APIRouter(prefix="/api/v1/ontology", tags=["本体构建"])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class OntologyRevision(Revision):
    pass


class BuildInput(Input):
    target: Stage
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
            "no joint release": "无 RAG 与 CQ 同时放行的单元",
            "configuration changed": "处理器或许可已变更，请重新提交新版本",
            "not resumable": "任务状态已变化，请刷新",
            "archive changed": "原件或结果归档校验失败",
        }.get(str(exc), "当前版本、放行或文件校验失败，请刷新并核查审核记录")
        raise HTTPException(409, reason) from None


@router.get("/builds")
def builds(request: Request):
    service: Workbench = request.app.state.ontology
    return {
        "handlers": list(service.handlers),
        "external": service.policy is not None,
        "retrieval": service.modules["terms"] is not None,
        "builds": [
            dict(
                **s.model_dump(mode="json"),
                calls=service.calls(s.build_id),
                compatible=s.request.config_digest == service.digest,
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


@router.get("/builds/{key}/report")
def report(request: Request, key: Digest):
    return checked(request.app.state.ontology.report, key)


@router.post("/builds/{key}/search")
def search(request: Request, key: Digest, body: SearchInput):
    return checked(request.app.state.ontology.search, key, body.query.strip())


@router.get("/builds/{key}/files/{name}")
def download(request: Request, key: Digest, name: str):
    if name not in ("ontology.owl", "ontology.ttl", "ontology.jsonld"):
        raise HTTPException(404, "无此导出文件")
    data = checked(request.app.state.ontology.download, key, name)
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{key[:12]}-{name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
