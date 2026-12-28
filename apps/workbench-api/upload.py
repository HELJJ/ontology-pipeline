"""Frozen U1–U6 boundary. No scheduler or external parser starts on import."""

from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Protocol

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from models import Digest, Gate, Model, Review, Text, Version, Waiver
from pydantic import Field, model_validator
from reading import Reading

Engine = Literal["mineru"]
Choice = Literal["auto", "mineru"]
Status = Literal[
    "queued",
    "submitting",
    "running",
    "recovering",
    "cancelling",
    "cancelled",
    "succeeded",
    "failed",
]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


class Capability(Model):
    engine: Literal["mineru", "docling"]
    selectable: bool
    reason: str


class RouteDecision(Model):
    requested: Choice
    engine: Engine
    reason: Text
    policy: Literal["pdf-v1"]
    scope: Literal["document"]


class Asset(Model):
    document_id: Digest
    name: str
    byte_size: Version
    pages: Version
    origin: Literal["trial", "upload"]
    created_at: datetime
    active_result_sha256: Digest | None


class AssetList(Model):
    total: Version
    items: list[Asset]


class BatchItem(Model):
    position: Version
    name: str
    document_id: Digest | None
    disposition: Literal["created", "duplicate", "rejected"]
    error: str | None

    @model_validator(mode="after")
    def check_disposition(self):
        rejected = self.disposition == "rejected"
        if rejected != (self.document_id is None) or rejected != bool(self.error):
            raise ValueError("Only rejected files carry errors and lack document IDs")
        return self


class Batch(Model):
    id: Text
    created_at: datetime
    items: list[BatchItem]


class ParseRequest(Model):
    document_id: Digest
    batch_id: Text | None = None
    engine: Choice = "auto"


class Attempt(Model):
    number: int = Field(ge=1)
    status: Status
    request_key: Text
    remote_id: str | None
    started_at: datetime
    finished_at: datetime | None
    progress: int | None = Field(ge=0, le=100)
    error: str | None


class ParseTask(Model):
    id: Text
    document_id: Digest
    batch_id: Text | None
    status: Status
    revision: Version
    route: RouteDecision
    created_at: datetime
    updated_at: datetime
    attempts: list[Attempt]
    error: str | None
    result_sha256: Digest | None


class TaskList(Model):
    total: Version
    items: list[ParseTask]


class TaskAction(Model):
    revision: Version
    action: Literal["retry", "cancel", "recover"]


class NormalizedResult(Model):
    document_id: Digest
    result_sha256: Digest
    engine: Engine
    pages: int = Field(ge=1)
    blocks: Version
    readable: bool
    error: str | None


class Preparation(Model):
    status: Literal["queued", "running", "ready", "failed"]
    error: str | None


class Candidate(Model):
    preparation: Preparation | None = None
    result: NormalizedResult
    task_id: Text | None
    created_at: datetime
    active: bool
    version: Version
    quality: Literal["PASS", "WARNING", "FAILED"] | None
    review: Review | None
    gate_version: Version | None
    gate: Gate | None
    waiver: Waiver | None = None

    @model_validator(mode="after")
    def check_release(self):
        if self.gate:
            for purpose in (self.gate.terms, self.gate.rag, self.gate.cq):
                if purpose.released and (
                    not self.active
                    or not self.result.readable
                    or self.quality not in ("PASS", "WARNING")
                    or self.gate_version != self.version
                    or purpose.decision != "pass"
                ):
                    raise ValueError("Unverified release")
        return self


class Activate(Model):
    result_sha256: Digest
    base_result_sha256: Digest | None
    base_version: Version
    actor: Text
    reason: Text


class RemoteState(Model):
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    progress: int | None = Field(ge=0, le=100)
    error: str | None


class Parser(Protocol):
    def decide(self, pdf: Path, request: ParseRequest) -> RouteDecision: ...
    def submit(self, pdf: Path, request_key: str) -> str: ...
    def recover(self, request_key: str) -> str | None: ...
    def poll(self, remote_id: str) -> RemoteState: ...
    def cancel(self, remote_id: str) -> bool: ...
    def collect(
        self, remote_id: str, document_id: str, staging: Path
    ) -> NormalizedResult: ...


class Assets(Protocol):
    def upload(self, files: list[UploadFile]) -> Batch: ...
    def batch(self, batch_id: str) -> Batch: ...
    def search(self, q: str, offset: int, limit: int) -> AssetList: ...
    def get(self, document_id: str) -> Asset: ...
    def pdf(self, document_id: str) -> Path: ...


class Tasks(Protocol):
    def create(self, body: ParseRequest) -> ParseTask: ...
    def search(
        self,
        document_id: str | None,
        batch_id: str | None,
        status: Status | None,
        offset: int,
        limit: int,
    ) -> TaskList: ...
    def get(self, task_id: str) -> ParseTask: ...
    def act(self, task_id: str, body: TaskAction) -> ParseTask: ...
    def recover(self) -> None: ...
    def close(self) -> None: ...


class Versions(Protocol):
    def restore(self) -> None: ...
    def candidates(self, document_id: str) -> list[Candidate]: ...
    def activate(self, document_id: str, body: Activate) -> Candidate: ...
    def preview(self, document_id: str, result_sha256: str) -> Reading: ...
    def image(
        self, document_id: str, result_sha256: str, physical_page: int, block_index: int
    ) -> bytes: ...


def service(request: Request, name: str):
    instance = getattr(request.app.state, name, None)
    if instance is None:
        raise HTTPException(501, "模块尚未接入")
    return instance


router = APIRouter(
    prefix="/api/v1",
    responses={
        404: {"description": "记录不存在"},
        409: {"description": "版本冲突或状态不允许"},
    },
)


@router.get("/engines")
def engines() -> list[Capability]:
    return [
        Capability(engine="mineru", selectable=True, reason="PDF 整份解析"),
        Capability(engine="docling", selectable=False, reason="尚未通过适配验收"),
    ]


@router.post(
    "/batches",
    status_code=201,
    responses={
        411: {"description": "需要明确上传长度"},
        413: {"description": "超出上传或磁盘限制"},
    },
)
def upload(
    request: Request,
    files: Annotated[
        list[UploadFile],
        File(
            min_length=1,
            json_schema_extra={
                "items": {
                    "type": "string",
                    "format": "binary",
                    "contentMediaType": "application/octet-stream",
                }
            },
        ),
    ],
) -> Batch:
    return service(request, "assets").upload(files)


@router.get("/batches/{batch_id}")
def batch(request: Request, batch_id: str) -> Batch:
    return service(request, "assets").batch(batch_id)


@router.get("/assets")
def assets(
    request: Request, q: str = "", offset: Offset = 0, limit: Limit = 20
) -> AssetList:
    return service(request, "assets").search(q, offset, limit)


asset = "/assets/{document_id}"


@router.get(asset)
def get_asset(request: Request, document_id: Digest) -> Asset:
    return service(request, "assets").get(document_id)


@router.get(
    asset + "/pdf",
    response_class=FileResponse,
    responses={
        n: {
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}}
            }
        }
        for n in (200, 206)
    },
)
def original(request: Request, document_id: Digest):
    return FileResponse(
        service(request, "assets").pdf(document_id), media_type="application/pdf"
    )


@router.post("/tasks", status_code=202)
def create_task(request: Request, body: ParseRequest) -> ParseTask:
    return service(request, "tasks").create(body)


@router.get("/tasks")
def parse_tasks(
    request: Request,
    document_id: Digest | None = None,
    batch_id: str | None = None,
    status: Status | None = None,
    offset: Offset = 0,
    limit: Limit = 20,
) -> TaskList:
    return service(request, "tasks").search(
        document_id, batch_id, status, offset, limit
    )


@router.get("/tasks/{task_id}")
def parse_task(request: Request, task_id: str) -> ParseTask:
    return service(request, "tasks").get(task_id)


@router.post("/tasks/{task_id}/actions", status_code=202)
def task_action(request: Request, task_id: str, body: TaskAction) -> ParseTask:
    return service(request, "tasks").act(task_id, body)


@router.get(asset + "/versions")
def candidates(request: Request, document_id: Digest) -> list[Candidate]:
    return service(request, "versions").candidates(document_id)


@router.post(asset + "/active")
def activate(request: Request, document_id: Digest, body: Activate) -> Candidate:
    return service(request, "versions").activate(document_id, body)


version = asset + "/versions/{result_sha256}"


@router.post(version + "/prepare", status_code=202)
def retry_preparation(
    request: Request, document_id: Digest, result_sha256: Digest
) -> Preparation:
    return service(request, "preparation").retry(document_id, result_sha256)


@router.get(version + "/preview")
def result_preview(
    request: Request, document_id: Digest, result_sha256: Digest
) -> Reading:
    return service(request, "versions").preview(document_id, result_sha256)


@router.get(
    version + "/pages/{physical_page}/images/{block_index}",
    response_class=Response,
    responses={200: {"content": {"image/webp": {}}}},
)
def result_image(
    request: Request,
    document_id: Digest,
    result_sha256: Digest,
    physical_page: int,
    block_index: int,
):
    data = service(request, "versions").image(
        document_id, result_sha256, physical_page, block_index
    )
    return Response(data, media_type="image/webp")
